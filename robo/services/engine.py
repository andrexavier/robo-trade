import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from decimal import Decimal

from robo.core.date_utils import timezone_now
from robo.core.logging import log_error
from robo.domain.contracts import CONTRACTS
from robo.domain.engine import EngineConfig, EngineEvent, EngineState, EventType, TradeRecord
from robo.domain.enums import OrderStatus
from robo.domain.market import Candle, Tick
from robo.domain.orders import Fill
from robo.domain.risk import PnLSnapshot, RiskAction
from robo.domain.strategy import Signal
from robo.services.broker.base import BrokerAdapter, BrokerError
from robo.services.market.candles import CandleAggregator
from robo.services.risk.manager import RiskManager, build_snapshot
from robo.services.strategy.base import Strategy

EventListener = Callable[[EngineEvent], Awaitable[None]]


class EngineError(Exception):
    """Comando recusado (ex.: iniciar com o robô travado)."""


class TradingEngine:
    """Liga estratégia, gestor de risco e corretora.

    Quem entrega os ticks deve segurar `lock` durante `handle_tick`, para os comandos
    do painel (iniciar, pausar, zerar) nunca rodarem no meio do processamento.
    """

    def __init__(
        self,
        config: EngineConfig,
        broker: BrokerAdapter,
        risk: RiskManager,
        strategy: Strategy,
        timeframe: timedelta = timedelta(minutes=5),
        trades_before: int = 0,
    ):
        self.config = config
        self.asset = config.asset
        self.spec = CONTRACTS[config.asset]
        self.broker = broker
        self.risk = risk
        self.strategy = strategy
        self.aggregator = CandleAggregator(timeframe)
        self.lock = asyncio.Lock()
        self.state = EngineState.IDLE
        self.candles: list[Candle] = []
        self.trades: list[TradeRecord] = []
        self.events: list[EngineEvent] = []
        self._current_trade: TradeRecord | None = None
        self._trades_before = trades_before  # operações do dia antes de um reinício
        self._now: datetime | None = None
        self._event_listeners: list[EventListener] = []
        broker.add_fill_listener(self._on_fill)
        if risk.state.is_locked:
            self.state = EngineState.LOCKED

    # ---- comandos do painel -------------------------------------------------------

    async def start(self) -> None:
        async with self.lock:
            if self.risk.is_locked(self._clock()):
                raise EngineError("Robô travado até o próximo pregão")
            if self.state is not EngineState.RUNNING:
                await self._set_state(EngineState.RUNNING, "Iniciado")

    async def pause(self) -> None:
        async with self.lock:
            if self.state is not EngineState.RUNNING:
                raise EngineError("Só dá para pausar com o robô rodando")
            await self._set_state(EngineState.PAUSED, "Pausado: sem novas entradas")

    async def flatten_and_stop(self) -> None:
        async with self.lock:
            await self._flatten("Zerar e parar (usuário)")
            if self.state is not EngineState.LOCKED:
                await self._set_state(EngineState.STOPPED, "Zerado e parado")

    @property
    def now(self) -> datetime | None:
        """Horário do último tick recebido."""
        return self._now

    def add_event_listener(self, listener: EventListener) -> None:
        self._event_listeners.append(listener)

    # ---- mercado ---------------------------------------------------------------------

    async def handle_tick(self, tick: Tick) -> None:
        if tick.asset is not self.asset:
            return
        self._now = tick.time
        closed = self.aggregator.add(tick)
        await self._cleanup_orphans()
        await self._enforce_risk()
        await self._trail(tick.price)
        if closed is not None:
            self.candles.append(closed)
            # a estratégia vê todos os candles, mesmo parada, para as médias estarem prontas
            signal = self.strategy.on_candle_closed(closed)
            if signal is not None:
                await self._on_signal(signal)

    async def snapshot(self) -> PnLSnapshot:
        position = await self.broker.get_position(self.asset)
        carried = self.risk.state.carried_realized_net
        if position.is_flat:  # sem posição não há resultado aberto para calcular
            return PnLSnapshot(position.realized_net + carried, Decimal("0"), 0)
        last = await self.broker.last_price(self.asset)
        snapshot = build_snapshot(position, last, self.spec, self.risk.slippage_ticks)
        return PnLSnapshot(
            realized_net=snapshot.realized_net + self.risk.state.carried_realized_net,
            open_net=snapshot.open_net,
            position_quantity=snapshot.position_quantity,
        )

    # ---- risco -----------------------------------------------------------------------

    async def _enforce_risk(self) -> None:
        now = self._clock()
        action = self.risk.evaluate(now, await self.snapshot())
        if action is RiskAction.FLATTEN_AND_LOCK:
            await self._flatten(f"Trava do dia: {self.risk.state.lock_reason}")
        elif action is RiskAction.FLATTEN_END_OF_DAY:
            await self._flatten("Horário de zeragem")
        if self.risk.is_locked(now) and self.state is not EngineState.LOCKED:
            await self._set_state(
                EngineState.LOCKED, f"Travado até o próximo pregão: {self.risk.state.lock_reason}"
            )

    # ---- sinais e entradas -----------------------------------------------------------

    async def _on_signal(self, signal: Signal) -> None:
        await self._emit(EventType.SIGNAL, f"{signal.side}: {signal.reason}")
        position = await self.broker.get_position(self.asset)
        if not position.is_flat:
            if position.side is signal.side:
                return
            if self.state in (EngineState.RUNNING, EngineState.PAUSED):
                await self._flatten("Cruzamento contrário")
        if self.state is EngineState.PAUSED:
            await self._emit(EventType.VETO, "Pausado: entrada ignorada")
            return
        if self.state is EngineState.RUNNING:
            await self._enter(signal)

    async def _enter(self, signal: Signal) -> None:
        side = signal.side
        quantity = self.config.quantity
        last = await self.broker.last_price(self.asset)
        stop_reference = last - side.sign * self.config.stop_points
        decision = self.risk.approve_entry(
            self._clock(), side, quantity, last, stop_reference, await self.snapshot()
        )
        if not decision.allowed:
            await self._emit(EventType.VETO, f"Entrada vetada: {decision.message}")
            return

        try:
            fill = await self.broker.send_market_order(self.asset, side, quantity, signal.reason)
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Entrada recusada pela corretora: {e}")
            return

        trade = TradeRecord(
            id=self._trades_before + len(self.trades) + 1,
            side=side,
            quantity=quantity,
            entry_price=fill.price,
            entry_time=fill.time,
            reason=signal.reason,
            fills=[fill],
            best_price=fill.price,
        )
        self.trades.append(trade)
        self._current_trade = trade
        await self._emit(EventType.ORDER, f"Entrada {side} {quantity} a {fill.price}")

        stop_price = fill.price - side.sign * self.config.stop_points
        try:
            stop = await self.broker.place_stop_order(
                self.asset, side.opposite, quantity, stop_price, "Stop"
            )
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Stop recusado ({e}); zerando por segurança")
            await self._flatten("Sem stop")
            return
        trade.stop_order_id = stop.id
        trade.stop_price = stop_price
        await self._emit(EventType.ORDER, f"Stop em {stop_price}")

        if self.config.partial_quantity:
            target_price = fill.price + side.sign * self.config.target_points
            try:
                target = await self.broker.place_limit_order(
                    self.asset, side.opposite, self.config.partial_quantity, target_price, "Alvo 1"
                )
            except BrokerError as e:
                await self._emit(EventType.ERROR, f"Alvo recusado ({e}); segue só com o stop")
                return
            trade.target_order_id = target.id
            await self._emit(EventType.ORDER, f"Alvo 1 em {target_price}")
            # o alvo pode executar dentro da própria chamada, antes de sabermos o id dele
            if target.status is OrderStatus.FILLED and not trade.partial_done:
                await self._on_partial(trade)

        await self._place_final_target(trade, fill.price)

    async def _place_final_target(self, trade: TradeRecord, entry_price: Decimal) -> None:
        if self.config.final_target_points is None or self._current_trade is not trade:
            return
        quantity = trade.quantity - self.config.partial_quantity
        price = entry_price + trade.side.sign * self.config.final_target_points
        try:
            order = await self.broker.place_limit_order(
                self.asset, trade.side.opposite, quantity, price, "Alvo final"
            )
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Alvo final recusado ({e}); segue com o stop")
            return
        trade.final_target_order_id = order.id
        await self._emit(EventType.ORDER, f"Alvo final em {price}")

    # ---- execuções -------------------------------------------------------------------

    async def _on_fill(self, fill: Fill) -> None:
        trade = self._current_trade
        if trade is None or fill in trade.fills:
            return
        trade.fills.append(fill)
        await self._emit(
            EventType.FILL, f"{fill.comment}: {fill.side} {fill.quantity} a {fill.price}"
        )

        position = await self.broker.get_position(self.asset)
        if position.is_flat:
            trade.close(fill.time, fill.price)
            self._current_trade = None
            summary = f"Operação {trade.id} encerrada: R$ {trade.result_net}"
            await self._emit(EventType.FILL, summary)
            await self.broker.cancel_all(self.asset)
            return

        if fill.order_id == trade.target_order_id and not trade.partial_done:
            await self._on_partial(trade)

    async def _on_partial(self, trade: TradeRecord) -> None:
        trade.partial_done = True
        position = await self.broker.get_position(self.asset)
        if trade.stop_order_id is None or position.is_flat:
            return
        remaining = abs(position.quantity)
        try:
            await self.broker.modify_order(
                trade.stop_order_id, price=trade.entry_price, quantity=remaining
            )
            trade.stop_price = trade.entry_price
            await self._emit(EventType.ORDER, f"Stop movido para a entrada ({trade.entry_price})")
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Não deu para mover o stop ({e}); zerando")
            await self._flatten("Stop na entrada recusado")

    async def _trail(self, price: Decimal) -> None:
        """Stop móvel: segue o melhor preço a favor, sem nunca recuar."""
        trade = self._current_trade
        trailing = self.config.trailing_points
        if trailing is None or trade is None or trade.stop_order_id is None:
            return
        sign = trade.side.sign
        if (price - trade.best_price) * sign <= 0:
            return
        trade.best_price = price
        desired = price - sign * trailing
        # antes da parcial, só começa a seguir quando já garantir pelo menos a entrada
        if not trade.partial_done and (desired - trade.entry_price) * sign < 0:
            return
        if trade.stop_price is not None and (desired - trade.stop_price) * sign <= 0:
            return
        try:
            await self.broker.modify_order(trade.stop_order_id, price=desired)
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Não deu para subir o stop móvel ({e})")
            return
        trade.stop_price = desired

    async def _cleanup_orphans(self) -> None:
        """Rede de segurança: sem posição, não pode sobrar ordem que abra uma sem querer."""
        position = await self.broker.get_position(self.asset)
        if not position.is_flat:
            return
        if await self.broker.open_orders(self.asset):
            await self.broker.cancel_all(self.asset)
            await self._emit(EventType.RISK, "Ordens sobrando sem posição foram canceladas")
        if self._current_trade is not None:
            trade, self._current_trade = self._current_trade, None
            trade.close(self._clock(), await self.broker.last_price(self.asset))
            await self._emit(
                EventType.RISK,
                f"Operação {trade.id} encerrada fora do robô (preço de saída aproximado)",
            )

    async def _flatten(self, reason: str) -> None:
        try:
            fill = await self.broker.flatten(self.asset, reason)
        except BrokerError as e:
            await self._emit(EventType.ERROR, f"Falha ao zerar ({reason}): {e}")
            return
        if fill is not None:
            await self._emit(EventType.RISK, f"Zerado: {reason}")

    # ---- utilidades ------------------------------------------------------------------

    def _clock(self) -> datetime:
        return self._now or timezone_now()

    async def _set_state(self, state: EngineState, message: str) -> None:
        self.state = state
        await self._emit(EventType.STATE, message)

    async def _emit(self, event_type: EventType, message: str) -> None:
        event = EngineEvent(time=self._clock(), type=event_type, message=message)
        self.events.append(event)
        for listener in self._event_listeners:
            try:
                await listener(event)
            except Exception as e:  # gravar ou avisar a tela nunca pode parar o robô
                log_error(f"Engine event listener failed: {e}")
