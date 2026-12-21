from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from robo.core.date_utils import B3_TZ
from robo.domain.contracts import CONTRACTS
from robo.domain.enums import Asset
from robo.domain.market import Tick
from robo.services.market.candles import CandleAggregator
from robo.services.market.simulated import SimulatedMarket

SESSION = date(2026, 12, 21)


def _tick(hour: int, minute: int, second: int, price: str, volume: int = 1) -> Tick:
    moment = datetime.combine(SESSION, time(hour, minute, second), tzinfo=B3_TZ)
    return Tick(asset=Asset.WIN, time=moment, price=Decimal(price), volume=volume)


@pytest.mark.unit
class TestSimulatedMarket:
    def test_same_seed_generates_same_session(self):
        first = list(SimulatedMarket(Asset.WIN, SESSION, seed=7, close_time=time(9, 30)).ticks())
        second = list(SimulatedMarket(Asset.WIN, SESSION, seed=7, close_time=time(9, 30)).ticks())
        assert first == second

    @pytest.mark.parametrize("asset", list(Asset))
    def test_prices_respect_tick_size(self, asset: Asset):
        spec = CONTRACTS[asset]
        market = SimulatedMarket(asset, SESSION, seed=1, close_time=time(10, 0))
        assert all(spec.round_to_tick(t.price) == t.price for t in market.ticks())

    def test_one_tick_per_second_within_session(self):
        ticks = list(SimulatedMarket(Asset.WIN, SESSION, seed=1, close_time=time(9, 10)).ticks())
        assert len(ticks) == 600
        assert ticks[0].time == datetime.combine(SESSION, time(9, 0), tzinfo=B3_TZ)
        assert ticks[-1].time == datetime.combine(SESSION, time(9, 9, 59), tzinfo=B3_TZ)
        assert all(t.asset is Asset.WIN for t in ticks)

    async def test_stream_yields_all_ticks(self):
        market = SimulatedMarket(Asset.WDO, SESSION, seed=3, close_time=time(9, 1))
        streamed = [tick async for tick in market.stream()]
        assert len(streamed) == 60


@pytest.mark.unit
class TestCandleAggregator:
    def test_builds_ohlcv_and_closes_on_next_bucket(self):
        aggregator = CandleAggregator(timedelta(minutes=5))
        assert aggregator.add(_tick(9, 0, 0, "130000", 2)) is None
        assert aggregator.add(_tick(9, 2, 0, "130050", 3)) is None
        assert aggregator.add(_tick(9, 4, 59, "129950", 1)) is None

        closed = aggregator.add(_tick(9, 5, 0, "130010"))

        assert closed is not None
        assert closed.start == datetime.combine(SESSION, time(9, 0), tzinfo=B3_TZ)
        assert (closed.open, closed.high, closed.low, closed.close) == (
            Decimal("130000"),
            Decimal("130050"),
            Decimal("129950"),
            Decimal("129950"),
        )
        assert closed.volume == 6
        assert aggregator.current is not None
        assert aggregator.current.start == datetime.combine(SESSION, time(9, 5), tzinfo=B3_TZ)

    def test_simulated_session_produces_full_5min_candles(self):
        market = SimulatedMarket(Asset.WIN, SESSION, seed=5, close_time=time(10, 0))
        aggregator = CandleAggregator()
        closed = [c for t in market.ticks() if (c := aggregator.add(t)) is not None]
        assert len(closed) == 11  # 12 candles na hora; o último segue aberto
        assert all(c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high for c in closed)
