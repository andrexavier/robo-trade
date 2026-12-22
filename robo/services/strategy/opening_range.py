from datetime import date, datetime, timedelta
from decimal import Decimal

from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import OpeningRangeConfig, Signal
from robo.services.strategy.base import Strategy


class OpeningRangeStrategy(Strategy):
    """Marca a máxima e a mínima dos primeiros minutos; compra/vende no primeiro fechamento fora.

    No máximo um sinal de cada lado por pregão.
    """

    def __init__(self, config: OpeningRangeConfig):
        self.config = config
        self._session: date | None = None
        self._range_end: datetime | None = None
        self._high: Decimal | None = None
        self._low: Decimal | None = None
        self._fired: set[Side] = set()

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        if candle.start.date() != self._session:
            self._session = candle.start.date()
            self._range_end = candle.start + timedelta(minutes=self.config.minutes)
            self._high, self._low = candle.high, candle.low
            self._fired = set()
        if candle.start < self._range_end:
            self._high = max(self._high, candle.high)
            self._low = min(self._low, candle.low)
            return None

        label = self.config.label
        if candle.close > self._high and Side.BUY not in self._fired:
            self._fired.add(Side.BUY)
            return Signal(Side.BUY, f"{label}: fechou acima de {self._high}")
        if candle.close < self._low and Side.SELL not in self._fired:
            self._fired.add(Side.SELL)
            return Signal(Side.SELL, f"{label}: fechou abaixo de {self._low}")
        return None
