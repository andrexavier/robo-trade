from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import DonchianConfig, Signal
from robo.services.strategy.base import Strategy
from robo.services.strategy.indicators import DonchianChannel


class DonchianStrategy(Strategy):
    """Compra no fechamento acima da máxima dos últimos N candles; vende abaixo da mínima."""

    def __init__(self, config: DonchianConfig):
        self.config = config
        self.channel = DonchianChannel(config.period)

    def on_candle_closed(self, candle: Candle) -> Signal | None:
        if not self.channel.add(candle):
            return None
        label = self.config.label
        if candle.close > self.channel.upper:
            return Signal(Side.BUY, f"{label}: fechou acima de {self.channel.upper}")
        if candle.close < self.channel.lower:
            return Signal(Side.SELL, f"{label}: fechou abaixo de {self.channel.lower}")
        return None
