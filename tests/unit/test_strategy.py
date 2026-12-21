from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import MovingAverageCrossConfig, MovingAverageType
from robo.services.strategy.indicators import ExponentialMovingAverage, SimpleMovingAverage
from robo.services.strategy.ma_cross import MovingAverageCrossStrategy


def candle(close: int) -> Candle:
    price = Decimal(close)
    return Candle(datetime(2026, 12, 21, tzinfo=UTC), price, price, price, price, 1)


@pytest.mark.unit
class TestIndicators:
    def test_sma_waits_for_full_window(self):
        sma = SimpleMovingAverage(3)
        assert sma.add(Decimal(1)) is None
        assert sma.add(Decimal(2)) is None
        assert sma.add(Decimal(3)) == Decimal(2)
        assert sma.add(Decimal(7)) == Decimal(4)

    def test_ema_seeds_with_sma_then_smooths(self):
        ema = ExponentialMovingAverage(3)  # alpha = 0,5
        for value in (1, 2):
            assert ema.add(Decimal(value)) is None
        assert ema.add(Decimal(3)) == Decimal(2)
        assert ema.add(Decimal(4)) == Decimal(3)


@pytest.mark.unit
class TestMovingAverageCrossStrategy:
    def setup_method(self):
        config = MovingAverageCrossConfig(
            fast_period=2, slow_period=3, average_type=MovingAverageType.SMA
        )
        self.strategy = MovingAverageCrossStrategy(config)

    def test_signals_buy_on_cross_up_and_sell_on_cross_down(self):
        signals = [self.strategy.on_candle_closed(candle(c)) for c in (10, 9, 8, 7, 12, 5, 3)]
        assert signals[:4] == [None, None, None, None]
        assert signals[4] is not None and signals[4].side is Side.BUY
        assert signals[5] is None
        assert signals[6] is not None and signals[6].side is Side.SELL

    def test_touch_without_crossing_is_not_a_signal(self):
        # SMA 2/3: fica acima, encosta (diff = 0) e volta para cima
        closes = (10, 11, 12, 12, 12, 13, 14)
        signals = [self.strategy.on_candle_closed(candle(c)) for c in closes]
        assert all(s is None for s in signals)

    def test_cross_through_zero_touch_still_signals(self):
        # abaixo, encosta, e só então passa para cima: um sinal só
        closes = (12, 11, 10, 10, 10, 11, 12)
        signals = [self.strategy.on_candle_closed(candle(c)) for c in closes]
        buys = [s for s in signals if s is not None]
        assert len(buys) == 1 and buys[0].side is Side.BUY

    def test_reason_describes_the_cross(self):
        signals = [self.strategy.on_candle_closed(candle(c)) for c in (10, 9, 8, 7, 12)]
        assert signals[-1] is not None
        assert "SMA 2/3" in signals[-1].reason

    def test_fast_must_be_shorter_than_slow(self):
        with pytest.raises(ValidationError):
            MovingAverageCrossConfig(fast_period=21, slow_period=9)
