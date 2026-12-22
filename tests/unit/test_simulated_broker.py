from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from robo.domain.enums import Asset, OrderStatus, Side
from robo.domain.market import Tick
from robo.domain.orders import Fill
from robo.services.broker.base import BrokerError
from robo.services.broker.simulated import SimulatedBroker

FEE = Decimal("0.30")  # WIN, por contrato, por lado
START = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class _Feed:
    def __init__(self, broker: SimulatedBroker, asset: Asset = Asset.WIN):
        self.broker = broker
        self.asset = asset
        self.seconds = 0

    async def price(self, value: str) -> None:
        self.seconds += 1
        tick = Tick(self.asset, START + timedelta(seconds=self.seconds), Decimal(value), 1)
        await self.broker.on_tick(tick)


@pytest.fixture
def broker() -> SimulatedBroker:
    return SimulatedBroker(slippage_ticks=1)


@pytest.fixture
async def feed(broker: SimulatedBroker) -> _Feed:
    feed = _Feed(broker)
    await feed.price("130000")
    return feed


@pytest.mark.unit
class TestSimulatedBroker:
    class TestMarketOrders:
        async def test_buy_fills_with_slippage_against_us(self, broker, feed):
            fill = await broker.send_market_order(Asset.WIN, Side.BUY, 2, "entrada")
            assert fill.price == Decimal("130005")
            assert fill.fee == FEE * 2

            position = await broker.get_position(Asset.WIN)
            assert position.quantity == 2
            assert position.average_price == Decimal("130005")

        async def test_sell_fills_with_slippage_against_us(self, broker, feed):
            fill = await broker.send_market_order(Asset.WIN, Side.SELL, 1, "entrada")
            assert fill.price == Decimal("129995")

        async def test_rejects_without_quote(self, broker):
            with pytest.raises(BrokerError, match="Sem cotação"):
                await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")

        async def test_rejects_non_positive_quantity(self, broker, feed):
            with pytest.raises(BrokerError, match="positiva"):
                await broker.send_market_order(Asset.WIN, Side.BUY, 0, "entrada")

    class TestStopOrders:
        async def test_sell_stop_triggers_and_realizes_loss_with_fees(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 2, "entrada")  # 130005
            await broker.place_stop_order(Asset.WIN, Side.SELL, 2, Decimal("129850"), "stop")

            await feed.price("129900")
            assert (await broker.get_position(Asset.WIN)).quantity == 2

            await feed.price("129850")
            position = await broker.get_position(Asset.WIN)
            assert position.is_flat
            # saída 129845 (1 tique de escorregamento): -160 pontos x 2 x R$0,20
            assert position.realized_pnl == Decimal("-64.00")
            assert position.fees == FEE * 4
            assert position.realized_net == Decimal("-65.20")

        async def test_stop_fills_at_worse_price_on_gap(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129850"), "stop")

            await feed.price("129700")

            fill = (await broker.get_position(Asset.WIN)).fills[-1]
            assert fill.price == Decimal("129695")

        async def test_buy_stop_triggers_on_rise(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.SELL, 1, "entrada")
            await broker.place_stop_order(Asset.WIN, Side.BUY, 1, Decimal("130100"), "stop")
            await feed.price("130100")
            assert (await broker.get_position(Asset.WIN)).is_flat

        async def test_rejects_price_off_tick(self, broker, feed):
            with pytest.raises(BrokerError, match="fora do tique"):
                await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129852"), "stop")

        async def test_rejects_stop_already_hit(self, broker, feed):
            with pytest.raises(BrokerError, match="já atingido"):
                await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("130100"), "stop")

        async def test_rejects_moving_stop_beyond_market(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            stop = await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129850"), "stop")
            with pytest.raises(BrokerError, match="já atingido"):
                await broker.modify_order(stop.id, price=Decimal("130050"))
            assert stop.price == Decimal("129850")

    class TestLimitOrders:
        async def test_partial_target_then_breakeven_stop(self, broker, feed):
            """Fluxo planejado: 2 contratos, parcial de 1 no alvo, stop do resto na entrada."""
            entry = await broker.send_market_order(Asset.WIN, Side.BUY, 2, "entrada")
            stop = await broker.place_stop_order(Asset.WIN, Side.SELL, 2, Decimal("129850"), "stop")
            await broker.place_limit_order(Asset.WIN, Side.SELL, 1, Decimal("130155"), "alvo 1")

            await feed.price("130160")
            position = await broker.get_position(Asset.WIN)
            assert position.quantity == 1
            assert position.realized_pnl == Decimal("30.00")  # 150 pontos x 1 x R$0,20

            await broker.modify_order(stop.id, price=entry.price, quantity=1)
            await feed.price("130005")

            assert position.is_flat
            # saída do restante em 130000 (escorregamento): -5 pontos = -R$1
            assert position.realized_pnl == Decimal("29.00")
            assert position.fees == FEE * 4

        async def test_limit_fills_at_limit_price_not_better(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            await broker.place_limit_order(Asset.WIN, Side.SELL, 1, Decimal("130100"), "alvo")
            await feed.price("130300")
            assert (await broker.get_position(Asset.WIN)).fills[-1].price == Decimal("130100")

        async def test_marketable_limit_fills_immediately_at_market(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            target = await broker.place_limit_order(
                Asset.WIN, Side.SELL, 1, Decimal("129900"), "alvo"
            )
            assert target.status is OrderStatus.FILLED
            assert (await broker.get_position(Asset.WIN)).fills[-1].price == Decimal("130000")

    class TestOrderManagement:
        async def test_cancelled_order_does_not_fill(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            stop = await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129850"), "stop")
            await broker.cancel_order(stop.id)
            await feed.price("129800")
            assert (await broker.get_position(Asset.WIN)).quantity == 1
            assert stop.status is OrderStatus.CANCELLED

        async def test_cannot_modify_filled_order(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            stop = await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129850"), "stop")
            await feed.price("129800")
            with pytest.raises(BrokerError, match="não está pendente"):
                await broker.modify_order(stop.id, price=Decimal("129900"))

        async def test_listener_cancelling_sibling_order_prevents_its_fill(self, broker, feed):
            """Duas ordens atingidas no mesmo tick: quem reage à primeira cancela a outra."""
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            first = await broker.place_stop_order(
                Asset.WIN, Side.SELL, 1, Decimal("129950"), "stop"
            )
            sibling = await broker.place_stop_order(
                Asset.WIN, Side.SELL, 1, Decimal("129900"), "stop extra"
            )

            async def _cancel_sibling(fill: Fill) -> None:
                if fill.order_id == first.id:
                    await broker.cancel_order(sibling.id)

            broker.add_fill_listener(_cancel_sibling)
            await feed.price("129800")  # gap atinge os dois

            position = await broker.get_position(Asset.WIN)
            assert position.is_flat
            assert sibling.status is OrderStatus.CANCELLED

        async def test_flatten_cancels_orders_and_closes_position(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.SELL, 2, "entrada")
            await broker.place_stop_order(Asset.WIN, Side.BUY, 2, Decimal("130150"), "stop")

            fill = await broker.flatten(Asset.WIN)

            assert fill is not None
            assert fill.side is Side.BUY
            assert fill.quantity == 2
            assert (await broker.get_position(Asset.WIN)).is_flat
            assert await broker.open_orders(Asset.WIN) == []

        async def test_flatten_keeps_stop_when_close_fails(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
            stop = await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129850"), "stop")

            async def _reject(*_args, **_kwargs):
                raise BrokerError("corretora fora do ar")

            with (
                patch.object(broker, "send_market_order", _reject),
                pytest.raises(BrokerError),
            ):
                await broker.flatten(Asset.WIN)

            assert stop.status is OrderStatus.PENDING

        async def test_failing_listener_does_not_block_other_listeners(self, broker, feed):
            seen: list[int] = []

            async def _broken(_fill: Fill) -> None:
                raise RuntimeError("falhou")

            async def _record(fill: Fill) -> None:
                seen.append(fill.order_id)

            broker.add_fill_listener(_broken)
            broker.add_fill_listener(_record)
            fill = await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")

            assert seen == [fill.order_id]

        async def test_flatten_when_flat_does_nothing(self, broker, feed):
            assert await broker.flatten(Asset.WIN) is None

    class TestNetting:
        async def test_average_price_and_money_are_rounded(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")  # 130005
            await feed.price("130005")
            await broker.send_market_order(Asset.WIN, Side.BUY, 2, "aumento")  # 130010
            position = await broker.get_position(Asset.WIN)
            assert position.average_price == Decimal("130008.3333")

            await feed.price("130000")
            await broker.send_market_order(Asset.WIN, Side.SELL, 3, "saída")  # 129995
            assert position.realized_pnl == Decimal("-8.00")
            assert position.realized_pnl.as_tuple().exponent == -2

        async def test_reversal_realizes_closed_part_and_opens_rest(self, broker, feed):
            await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")  # 130005
            await feed.price("130100")
            await broker.send_market_order(Asset.WIN, Side.SELL, 3, "virada")  # 130095

            position = await broker.get_position(Asset.WIN)
            assert position.quantity == -2
            assert position.average_price == Decimal("130095")
            assert position.realized_pnl == Decimal("18.00")  # 90 pontos x 1 x R$0,20

        async def test_assets_are_independent(self, broker, feed):
            wdo = _Feed(broker, Asset.WDO)
            await wdo.price("5500.0")
            fill = await broker.send_market_order(Asset.WDO, Side.BUY, 1, "entrada")
            assert fill.price == Decimal("5500.5")
            assert fill.fee == Decimal("1.20")
            assert (await broker.get_position(Asset.WIN)).is_flat


@pytest.mark.unit
class TestBacktestFills:
    async def test_stop_fills_at_stop_price_on_continuous_path(self):
        broker = SimulatedBroker(slippage_ticks=1)
        feed = _Feed(broker)
        await feed.price("130000")
        await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
        await broker.place_stop_order(Asset.WIN, Side.SELL, 1, Decimal("129900"), "stop")

        tick = Tick(Asset.WIN, START + timedelta(minutes=5), Decimal("129700"), 1, continuous=True)
        await broker.on_tick(tick)

        fill = (await broker.get_position(Asset.WIN)).fills[-1]
        assert fill.price == Decimal("129895")  # no stop, não no fundo do candle

    async def test_limit_needs_price_through_when_configured(self):
        broker = SimulatedBroker(slippage_ticks=1, limit_through_ticks=1)
        feed = _Feed(broker)
        await feed.price("130000")
        await broker.send_market_order(Asset.WIN, Side.BUY, 1, "entrada")
        await broker.place_limit_order(Asset.WIN, Side.SELL, 1, Decimal("130100"), "alvo")

        await feed.price("130100")  # só encostou
        assert (await broker.get_position(Asset.WIN)).quantity == 1
        await feed.price("130105")
        position = await broker.get_position(Asset.WIN)
        assert position.quantity == 0
        assert position.fills[-1].price == Decimal("130100")
