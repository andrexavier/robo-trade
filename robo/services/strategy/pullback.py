from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import PullbackConfig, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import ExponentialMovingAverage


class PullbackStrategy(Strategy):
    """Tendência de alta (rápida acima da lenta): o candle encosta na rápida e fecha acima dela."""

    def __init__(self, config: PullbackConfig):
        self.config = config
        self.fast = ExponentialMovingAverage(config.fast_period)
        self.slow = ExponentialMovingAverage(config.slow_period)

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        fast = self.fast.add(candle.close)
        slow = self.slow.add(candle.close)
        if fast is None or slow is None:
            return None
        label = self.config.label
        if fast > slow and candle.low <= fast < candle.close:
            return Signal(Side.BUY, f"{label}: recuou até a média em alta e voltou")
        if fast < slow and candle.high >= fast > candle.close:
            return Signal(Side.SELL, f"{label}: subiu até a média em baixa e voltou")
        return None
