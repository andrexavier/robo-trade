import asyncio
import contextlib
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import WebSocket
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robo.core.date_utils import b3_now, timezone_now
from robo.core.logging import log_error, log_info
from robo.core.settings import settings
from robo.domain.contracts import CONTRACTS
from robo.domain.engine import EngineConfig, EngineEvent, EventType
from robo.domain.market import Candle, Tick
from robo.domain.risk import PnLSnapshot, RiskConfig, RiskState
from robo.domain.strategy import MovingAverageCrossConfig
from robo.models.engine_event import EngineEventLog
from robo.models.trading_day import TradingDay
from robo.repositories.engine_event import EngineEventRepository
from robo.repositories.trade import TradeRepository
from robo.repositories.trading_day import TradingDayRepository
from robo.schemas.robot import CandleSchema, DayConfigSchema, EventSchema, StatusSchema
from robo.services.broker.base import BrokerError
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.market.simulated import SimulatedMarket
from robo.services.recorder import EngineRecorder
from robo.services.risk.manager import RiskManager
from robo.services.simulation import SimulationRunner
from robo.services.strategy.ma_cross import MovingAverageCrossStrategy

STATUS_PUSH_INTERVAL = 0.5  # segundos reais entre atualizações de status na tela
CLIENT_QUEUE_SIZE = 200  # mensagens acumuladas antes de desistir de uma tela lenta


class _ScreenClient:
    """Uma tela conectada, com fila própria: tela lenta nunca segura o robô."""

    def __init__(self, websocket: WebSocket, on_failure: Any):
        self.websocket = websocket
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
        self._on_failure = on_failure
        self.task = asyncio.create_task(self._pump())

    def offer(self, message: dict[str, Any]) -> bool:
        try:
            self.queue.put_nowait(message)
            return True
        except asyncio.QueueFull:
            return False

    async def _pump(self) -> None:
        try:
            while True:
                await self.websocket.send_json(await self.queue.get())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log_error(f"WebSocket send failed: {e}")
            self._on_failure(self.websocket)


def _new_day(session_date: date, previous: TradingDay | None) -> TradingDay:
    """Pregão novo herda a configuração do anterior; o estado de risco começa zerado."""
    if previous is not None:
        engine_config, risk_config = previous.engine_config, previous.risk_config
    else:
        defaults = DayConfigSchema()
        engine_config = defaults.engine.model_dump(mode="json")
        risk_config = defaults.risk.model_dump(mode="json")
    return TradingDay(
        session_date=session_date,
        asset=EngineConfig(**engine_config).asset,
        simulated=True,
        engine_config=engine_config,
        risk_config=risk_config,
    )


def convert_candle(candle: Candle) -> CandleSchema:
    return CandleSchema(
        time=candle.start,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
    )


def _progress(value: Decimal, limit: Decimal) -> float:
    return float(min(max(value / limit, Decimal("0")), Decimal("1")))


class RobotRuntime:
    """Mantém o robô do dia vivo em segundo plano: mercado simulado, motor, gravação e telas."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        speed: float | None = settings.SIM_SPEED,
        seed: int | None = settings.SIM_SEED,
        autostart_feed: bool = True,
    ):
        self.session_factory = session_factory
        self.speed = speed
        self.seed = seed
        self.autostart_feed = autostart_feed
        self.day_id: int = 0
        self.session_date: date = b3_now().date()
        self._task: asyncio.Task[None] | None = None
        self._clients: dict[WebSocket, _ScreenClient] = {}
        self._last_status_push = 0.0

    # ---- ciclo de vida ----------------------------------------------------------------

    async def startup(self) -> None:
        today = b3_now().date()
        async with self.session_factory() as session, session.begin():
            repository = TradingDayRepository(session)
            day = await repository.get_by_date(today)
            if day is None:
                day = await repository.create(_new_day(today, await repository.get_latest()))
            trades_before = len(await TradeRepository(session).list_by_day(day.id))
            await self._close_orphan_trades(session, day)
        self._build(day, trades_before)
        log_info(f"Pregão {day.session_date} carregado ({day.asset})")

    async def shutdown(self) -> None:
        await self._stop_feed()
        for websocket in list(self._clients):
            self.disconnect(websocket)

    async def _close_orphan_trades(self, session: AsyncSession, day: TradingDay) -> None:
        """No simulado, a posição some com o processo; a operação aberta é encerrada no log.

        Com o MT5 a posição continua na corretora e precisa ser reconhecida (fase 3).
        """
        repository = TradeRepository(session)
        for trade in await repository.list_open_by_day(day.id):
            trade.exit_time = timezone_now()
            await repository.update(trade)
            await EngineEventRepository(session).create(
                EngineEventLog(
                    trading_day_id=day.id,
                    time=trade.exit_time,
                    type=EventType.RISK,
                    message=f"Operação {trade.number} encerrada no reinício do servidor",
                )
            )

    def _build(self, day: TradingDay, trades_before: int = 0) -> None:
        engine_config = EngineConfig(**day.engine_config)
        risk_config = RiskConfig(**day.risk_config)
        risk_state = RiskState(
            session_date=day.session_date,
            trades_count=day.trades_count,
            carried_realized_net=day.realized_net,
            lock_reason=day.lock_reason,
            locked_at=day.locked_at,
        )
        spec = CONTRACTS[engine_config.asset]
        risk = RiskManager(risk_config, spec, risk_state)
        # rede de segurança: se a gravação da trava falhou, o resultado do dia trava de novo
        carried = PnLSnapshot(day.realized_net, open_net=Decimal("0"), position_quantity=0)
        risk.lock_if_limits_hit(day.locked_at or timezone_now(), carried)
        self.day_id = day.id
        self.session_date = day.session_date
        self.simulated = day.simulated
        self.broker = SimulatedBroker()
        self.engine = TradingEngine(
            engine_config,
            self.broker,
            risk,
            MovingAverageCrossStrategy(MovingAverageCrossConfig()),
            trades_before=trades_before,
        )
        self.recorder = EngineRecorder(self.session_factory, day.id, self.engine)
        self.engine.add_event_listener(self._on_event)
        self.market = SimulatedMarket(engine_config.asset, day.session_date, seed=self.seed)
        self.runner = SimulationRunner(self.market, self.broker, self.engine, self._on_tick)
        if self.autostart_feed:
            self._task = asyncio.create_task(self.runner.run(self.speed))

    async def _stop_feed(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    # ---- comandos que mexem no dia -----------------------------------------------------

    async def apply_config(self, config: DayConfigSchema, day: TradingDay) -> None:
        """Troca de ativo recomeça o pregão simulado; o resto vale na hora."""
        if config.engine.asset is self.engine.asset:
            self.engine.config = config.engine
            self.engine.risk.config = config.risk
            return
        await self._stop_feed()
        self._build(day)

    async def new_simulated_day(self) -> None:
        async with self.session_factory() as session, session.begin():
            repository = TradingDayRepository(session)
            current = await repository.get_by_id(self.day_id)
            latest = await repository.get_latest()
            next_date = (latest.session_date if latest else self.session_date) + timedelta(days=1)
            day = await repository.create(_new_day(next_date, current))
        await self._stop_feed()
        self._build(day)
        log_info(f"Novo pregão simulado: {next_date}")

    def set_speed(self, speed: float) -> None:
        self.speed = speed
        self.runner.speed = speed

    # ---- tempo real --------------------------------------------------------------------

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        client = _ScreenClient(websocket, self.disconnect)
        self._clients[websocket] = client
        client.offer({"type": "status", "data": await self._status_json()})

    def disconnect(self, websocket: WebSocket) -> None:
        client = self._clients.pop(websocket, None)
        if client is not None:
            client.task.cancel()

    async def _broadcast(self, message: dict[str, Any]) -> None:
        for websocket, client in list(self._clients.items()):
            if not client.offer(message):
                log_error("WebSocket client too slow; disconnecting")
                self.disconnect(websocket)

    async def _on_tick(self, _tick: Tick) -> None:
        now = time.monotonic()
        if not self._clients or now - self._last_status_push < STATUS_PUSH_INTERVAL:
            return
        self._last_status_push = now
        await self._broadcast({"type": "status", "data": await self._status_json()})

    async def _on_event(self, event: EngineEvent) -> None:
        if not self._clients:
            return
        data = EventSchema(time=event.time, type=event.type, message=event.message)
        await self._broadcast({"type": "event", "data": data.model_dump(mode="json")})

    async def _status_json(self) -> dict[str, Any]:
        return (await self.status()).model_dump(mode="json")

    # ---- leitura -----------------------------------------------------------------------

    async def status(self) -> StatusSchema:
        engine = self.engine
        risk = engine.risk
        position = await self.broker.get_position(engine.asset)
        try:
            last_price: Decimal | None = await self.broker.last_price(engine.asset)
            snapshot = await engine.snapshot()
            realized, open_net = snapshot.realized_net, snapshot.open_net
        except BrokerError:  # mercado ainda sem cotação
            last_price = None
            realized, open_net = risk.state.carried_realized_net, Decimal("0")
        total = realized + open_net
        current = engine.aggregator.current
        return StatusSchema(
            state=engine.state,
            session_date=self.session_date,
            simulated=self.simulated,
            market_open=not self.runner.finished,
            market_time=engine.now,
            speed=self.speed,
            last_price=last_price,
            position_quantity=position.quantity,
            average_price=None if position.is_flat else position.average_price,
            realized_net=realized,
            open_net=open_net,
            total=total,
            target_progress=_progress(total, risk.config.daily_target),
            loss_progress=_progress(-total, risk.config.daily_loss_limit),
            lock_reason=risk.state.lock_reason,
            trades_count=risk.state.trades_count,
            config=DayConfigSchema(engine=engine.config, risk=risk.config),
            current_candle=convert_candle(current) if current else None,
        )
