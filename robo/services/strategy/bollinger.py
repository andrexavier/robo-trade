from decimal import Decimal

from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import BollingerConfig, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import BollingerBands


class BollingerStrategy(Strategy):
    """Compra quando fecha de volta acima da banda de baixo depois de fechar abaixo dela."""

    def __init__(self, config: BollingerConfig):
        self.config = config
        self.bands = BollingerBands(config.period, config.width)
        self._was_below = False
        self._was_above = False

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        if not self.bands.add(candle.close):
            return None
        lower: Decimal = self.bands.lower
        upper: Decimal = self.bands.upper
        signal = None
        label = self.config.label
        if self._was_below and candle.close > lower:
            signal = Signal(Side.BUY, f"{label}: voltou para dentro da banda de baixo")
        elif self._was_above and candle.close < upper:
            signal = Signal(Side.SELL, f"{label}: voltou para dentro da banda de cima")
        self._was_below = candle.close < lower
        self._was_above = candle.close > upper
        return signal
