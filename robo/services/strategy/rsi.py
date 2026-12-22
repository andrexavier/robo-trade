from decimal import Decimal

from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import RsiConfig, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import RelativeStrengthIndex


class RsiStrategy(Strategy):
    """Compra quando o IFR volta acima da sobrevenda; vende quando volta abaixo da sobrecompra."""

    def __init__(self, config: RsiConfig):
        self.config = config
        self.rsi = RelativeStrengthIndex(config.period)
        self._previous: Decimal | None = None

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        value = self.rsi.add(candle.close)
        previous, self._previous = self._previous, value
        if value is None or previous is None:
            return None
        label = self.config.label
        if previous < self.config.oversold <= value:
            return Signal(Side.BUY, f"{label}: saiu da sobrevenda ({value:.0f})")
        if previous > self.config.overbought >= value:
            return Signal(Side.SELL, f"{label}: saiu da sobrecompra ({value:.0f})")
        return None
