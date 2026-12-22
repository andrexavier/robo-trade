from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import Signal, VwapPullbackConfig
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import SessionVwap


class VwapPullbackStrategy(Strategy):
    """Depois de `confirm` fechamentos acima da VWAP, compra quando encosta nela e fecha acima."""

    def __init__(self, config: VwapPullbackConfig):
        self.config = config
        self.vwap = SessionVwap()
        self._above = 0  # fechamentos seguidos acima (positivo) ou abaixo (negativo)

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        session_changed = candle.start.date() != self.vwap.session
        previous_vwap = None if session_changed else self.vwap.value
        vwap = self.vwap.add(candle)
        if session_changed:
            self._above = 0
        signal = None
        if previous_vwap is not None:
            label = self.config.label
            touched = candle.low <= vwap <= candle.high
            if self._above >= self.config.confirm and touched and candle.close > vwap:
                signal = Signal(Side.BUY, f"{label}: tocou a VWAP em alta e voltou")
            elif -self._above >= self.config.confirm and touched and candle.close < vwap:
                signal = Signal(Side.SELL, f"{label}: tocou a VWAP em baixa e voltou")
        if candle.close > vwap:
            self._above = max(self._above, 0) + 1
        elif candle.close < vwap:
            self._above = min(self._above, 0) - 1
        return signal
