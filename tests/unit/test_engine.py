from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from robo.core.date_utils import B3_TZ
from robo.domain.contracts import CONTRACTS
from robo.domain.engine import EngineConfig, EngineState, EventType
from robo.domain.enums import Asset, OrderType, Side
from robo.domain.market import Candle, Tick
from robo.domain.risk import LockReason, RiskConfig, RiskState
from robo.domain.strategy import Signal
from robo.services.broker.base import BrokerError
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import EngineError, TradingEngine
from robo.services.risk.manager import RiskManager
from robo.services.strategy.base import Strategy

SESSION = date(2026, 12, 21)
FEE = Decimal("0.30")


class ScriptedStrategy(Strategy):
    def __init__(self) -> None:
        self.next_signal: Signal | None = None

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        signal, self.next_signal = self.next_signal, None
        return signal


class Harness:
    def __init__(self, risk_config: RiskConfig | None = None, start: time = time(10, 0)):
        self.broker = SimulatedBroker(slippage_ticks=1)
        self.strategy = ScriptedStrategy()
        self.risk = RiskManager(
            risk_config or RiskConfig(),
            CONTRACTS[Asset.WIN],
            RiskState(session_date=SESSION),
            slippage_ticks=1,
        )
        self.engine = TradingEngine(EngineConfig(), self.broker, self.risk, self.strategy)
        self.now = datetime.combine(SESSION, start, tzinfo=B3_TZ)

    async def tick(self, price: str, at: datetime | None = None) -> None:
        self.now = at or self.now + timedelta(seconds=1)
        tick = Tick(Asset.WIN, self.now, Decimal(price), 1)
        async with self.engine.lock:
            await self.broker.on_tick(tick)
            await self.engine.handle_tick(tick)

    async def signal(self, side: Side, price: str) -> None:
        """Emite o sinal no fechamento do candle, levando o relógio ao próximo candle de 5 min."""
        self.strategy.next_signal = Signal(side, "teste")
        minutes = (self.now.minute // 5 + 1) * 5
        boundary = self.now.replace(minute=0, second=0) + timedelta(minutes=minutes)
        await self.tick(price, at=boundary)

    async def position(self):
        return await self.broker.get_position(Asset.WIN)

    async def orders(self):
        return await self.broker.open_orders(Asset.WIN)

    def event_types(self) -> list[EventType]:
        return [e.type for e in self.engine.events]


@pytest.fixture
async def harness() -> Harness:
    h = Harness()
    await h.tick("130000")
    return h


@pytest.fixture
async def running(harness: Harness) -> Harness:
    await harness.engine.start()
    return harness


@pytest.fixture
async def in_trade(running: Harness) -> Harness:
    await running.signal(Side.BUY, "130000")  # entrada a 130005 (escorregamento)
    return running


@pytest.mark.unit
class TestEngineConfig:
    def test_defaults_per_asset(self):
        assert EngineConfig(asset=Asset.WIN).stop_points == Decimal("150")
        assert EngineConfig(asset=Asset.WDO).stop_points == Decimal("2")

    @pytest.mark.parametrize(
        "asset,field,points",
        [
            (Asset.WIN, "stop_points", "152"),
            (Asset.WIN, "target_points", "153"),
            (Asset.WDO, "stop_points", "2.2"),
        ],
    )
    def test_points_must_be_multiple_of_tick(self, asset: Asset, field: str, points: str):
        with pytest.raises(ValidationError, match="múltiplo do tique"):
            EngineConfig(asset=asset, **{field: Decimal(points)})

    def test_partial_must_be_smaller_than_quantity(self):
        with pytest.raises(ValidationError, match="parcial"):
            EngineConfig(quantity=2, partial_quantity=2)


@pytest.mark.unit
class TestTradingEngine:
    class TestEntries:
        async def test_ignores_signals_before_start(self, harness):
            await harness.signal(Side.BUY, "130000")
            assert (await harness.position()).is_flat
            assert EventType.SIGNAL in harness.event_types()

        async def test_entry_places_stop_and_partial_target(self, in_trade):
            position = await in_trade.position()
            assert position.quantity == 2
            assert position.average_price == Decimal("130005")

            orders = {o.type: o for o in await in_trade.orders()}
            assert orders[OrderType.STOP].price == Decimal("129855")
            assert orders[OrderType.STOP].quantity == 2
            assert orders[OrderType.LIMIT].price == Decimal("130155")
            assert orders[OrderType.LIMIT].quantity == 1

            trade = in_trade.engine.trades[0]
            assert trade.reason == "teste"
            assert trade.is_open

        async def test_veto_after_last_entry_time(self):
            h = Harness(start=time(16, 58))
            await h.tick("130000")
            await h.engine.start()
            await h.signal(Side.BUY, "130000")  # fecha às 17:00
            assert (await h.position()).is_flat
            assert any("horário máximo" in e.message for e in h.engine.events)

        async def test_same_side_signal_keeps_position(self, in_trade):
            await in_trade.signal(Side.BUY, "130050")
            assert (await in_trade.position()).quantity == 2
            assert len(in_trade.engine.trades) == 1

        async def test_opposite_signal_closes_and_reverses(self, in_trade):
            await in_trade.signal(Side.SELL, "130050")
            position = await in_trade.position()
            assert position.quantity == -2
            assert len(in_trade.engine.trades) == 2
            assert not in_trade.engine.trades[0].is_open
            stops = [o for o in await in_trade.orders() if o.type is OrderType.STOP]
            assert len(stops) == 1
            assert stops[0].side is Side.BUY

    class TestExits:
        async def test_partial_then_stop_at_entry(self, in_trade):
            await in_trade.tick("130160")
            assert (await in_trade.position()).quantity == 1
            stop = next(o for o in await in_trade.orders() if o.type is OrderType.STOP)
            assert stop.price == Decimal("130005")
            assert stop.quantity == 1

            await in_trade.tick("130005")

            assert (await in_trade.position()).is_flat
            assert await in_trade.orders() == []
            trade = in_trade.engine.trades[0]
            assert not trade.is_open
            # +150 pts no alvo (R$ 30) e -5 pts no resto (R$ 1), menos 4 x R$ 0,30
            assert trade.result_net == Decimal("27.80")

        async def test_stop_cancels_pending_target(self, in_trade):
            await in_trade.tick("129855")
            assert (await in_trade.position()).is_flat
            assert await in_trade.orders() == []
            # saída a 129850: -155 pts x 2 x 0,20 = -62, menos 4 x R$ 0,30
            assert in_trade.engine.trades[0].result_net == Decimal("-63.20")

        async def test_flattens_at_end_of_day(self):
            h = Harness(start=time(16, 50))
            await h.tick("130000")
            await h.engine.start()
            await h.signal(Side.BUY, "130000")
            assert (await h.position()).quantity == 2

            await h.tick("130010", at=datetime.combine(SESSION, time(17, 40), tzinfo=B3_TZ))

            assert (await h.position()).is_flat
            assert await h.orders() == []

    class TestCommands:
        async def test_pause_blocks_new_entries(self, running):
            await running.engine.pause()
            await running.signal(Side.BUY, "130000")
            assert (await running.position()).is_flat
            assert running.engine.state is EngineState.PAUSED

        async def test_pause_keeps_position_and_protection(self, in_trade):
            await in_trade.engine.pause()
            await in_trade.tick("130020")
            assert (await in_trade.position()).quantity == 2
            assert len(await in_trade.orders()) == 2

        async def test_pause_requires_running(self, harness):
            with pytest.raises(EngineError):
                await harness.engine.pause()

        async def test_flatten_and_stop(self, in_trade):
            await in_trade.engine.flatten_and_stop()
            assert (await in_trade.position()).is_flat
            assert await in_trade.orders() == []
            assert in_trade.engine.state is EngineState.STOPPED

            await in_trade.engine.start()
            assert in_trade.engine.state is EngineState.RUNNING

    class TestRiskLocks:
        async def test_gap_past_loss_limit_locks_engine(self, in_trade):
            await in_trade.tick("129500")
            assert (await in_trade.position()).is_flat
            assert in_trade.engine.state is EngineState.LOCKED
            assert in_trade.risk.state.lock_reason is LockReason.LOSS_LIMIT

            with pytest.raises(EngineError, match="travado"):
                await in_trade.engine.start()

        async def test_target_hit_with_open_result_flattens_and_locks(self):
            h = Harness(risk_config=RiskConfig(daily_target=Decimal("50")))
            await h.tick("130000")
            await h.engine.start()
            await h.signal(Side.BUY, "130000")

            await h.tick("130400")

            assert (await h.position()).is_flat
            assert await h.orders() == []
            assert h.engine.state is EngineState.LOCKED
            assert h.risk.state.lock_reason is LockReason.TARGET_HIT

        async def test_locked_engine_ignores_signals(self, in_trade):
            await in_trade.tick("129500")
            await in_trade.signal(Side.BUY, "129500")
            assert (await in_trade.position()).is_flat

    class TestSafety:
        async def test_rejected_stop_flattens_immediately(self, running):
            async def _reject(*_args, **_kwargs):
                raise BrokerError("recusado")

            with patch.object(running.broker, "place_stop_order", _reject):
                await running.signal(Side.BUY, "130000")

            assert (await running.position()).is_flat
            assert EventType.ERROR in running.event_types()

        async def test_rejected_breakeven_flattens_rest(self, in_trade):
            async def _reject(*_args, **_kwargs):
                raise BrokerError("recusado")

            with patch.object(in_trade.broker, "modify_order", _reject):
                await in_trade.tick("130160")

            assert (await in_trade.position()).is_flat
            assert await in_trade.orders() == []

        async def test_target_filled_on_placement_still_moves_stop(self, running):
            """Se o alvo executa dentro da própria colocação, a parcial não pode passar batida."""
            original = running.broker.place_limit_order

            async def _price_jumps_then_place(*args, **kwargs):
                jump = Tick(Asset.WIN, running.now, Decimal("130200"), 1)
                await running.broker.on_tick(jump)
                return await original(*args, **kwargs)

            with patch.object(running.broker, "place_limit_order", _price_jumps_then_place):
                await running.signal(Side.BUY, "130000")

            assert (await running.position()).quantity == 1
            stop = next(o for o in await running.orders() if o.type is OrderType.STOP)
            assert stop.quantity == 1
            assert stop.price == Decimal("130005")
            assert running.engine.trades[0].partial_done

        async def test_ignores_ticks_of_other_asset(self, running):
            candles_before = len(running.engine.candles)
            wdo = Tick(Asset.WDO, running.now + timedelta(minutes=10), Decimal("5500"), 1)
            async with running.engine.lock:
                await running.engine.handle_tick(wdo)
            assert len(running.engine.candles) == candles_before
            assert running.engine.aggregator.current is not None
            assert running.engine.aggregator.current.close == Decimal("130000")

        async def test_orphan_orders_are_cancelled_when_flat(self, running):
            await running.broker.place_limit_order(
                Asset.WIN, Side.SELL, 1, Decimal("130500"), "sobra"
            )
            await running.tick("130000")
            assert await running.orders() == []
            assert EventType.RISK in running.event_types()

        async def test_trade_closed_outside_robot_gets_exit_and_event(self, in_trade):
            """Posição zerada sem passar pelo robô (ex.: manualmente na plataforma)."""
            position = await in_trade.position()
            position.quantity = 0
            await in_trade.tick("130020")

            trade = in_trade.engine.trades[0]
            assert not trade.is_open
            assert trade.exit_price == Decimal("130020")
            assert "fora do robô" in in_trade.engine.events[-1].message

        async def test_event_listener_receives_events(self, harness):
            received = []

            async def _listen(event):
                received.append(event.type)

            harness.engine.add_event_listener(_listen)
            await harness.engine.start()
            assert received == [EventType.STATE]
