from decimal import Decimal

from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import MovingAverageCrossConfig, MovingAverageType, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import (
    ExponentialMovingAverage,
    MovingAverage,
    SimpleMovingAverage,
)


def _build_average(average_type: MovingAverageType, period: int) -> MovingAverage:
    if average_type is MovingAverageType.EMA:
        return ExponentialMovingAverage(period)
    return SimpleMovingAverage(period)


class MovingAverageCrossStrategy(Strategy):
    """Compra quando a média rápida cruza a lenta para cima; vende no cruzamento para baixo."""

    def __init__(self, config: MovingAverageCrossConfig):
        self.config = config
        self.fast = _build_average(config.average_type, config.fast_period)
        self.slow = _build_average(config.average_type, config.slow_period)
        self._previous_diff: Decimal | None = None

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        fast = self.fast.add(candle.close)
        slow = self.slow.add(candle.close)
        if fast is None or slow is None:
            return None

        diff = fast - slow
        if diff == 0:  # médias encostadas não é cruzamento; espera o lado mudar
            return None
        previous, self._previous_diff = self._previous_diff, diff
        if previous is None:
            return None

        label = f"{self.config.average_type} {self.config.fast_period}/{self.config.slow_period}"
        if previous < 0 < diff:
            return Signal(Side.BUY, f"{label}: rápida cruzou a lenta para cima")
        if previous > 0 > diff:
            return Signal(Side.SELL, f"{label}: rápida cruzou a lenta para baixo")
        return None
