from robo.domain.market import Candle
from robo.domain.strategy import FilterConfig, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import ExponentialMovingAverage, SessionVwap


class FilteredStrategy(Strategy):
    """Repassa só os sinais que passam nos filtros. Os filtros veem todos os candles."""

    def __init__(self, inner: Strategy, filters: FilterConfig):
        self.inner = inner
        self.filters = filters
        period = filters.trend_period
        self.trend = ExponentialMovingAverage(period) if period else None
        self.vwap = SessionVwap() if filters.vwap_side else None

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        trend = self.trend.add(candle.close) if self.trend else None
        vwap = self.vwap.add(candle) if self.vwap else None
        signal = self.inner.on_candle_closed(candle)
        if signal is None:
            return None
        sign = signal.side.sign
        if self.trend is not None and (trend is None or (candle.close - trend) * sign <= 0):
            return None
        if vwap is not None and (candle.close - vwap) * sign <= 0:
            return None
        moment = candle.start.time()
        if any(w.start <= moment < w.end for w in self.filters.skip_windows):
            return None
        return signal
