from abc import ABC, abstractmethod

from robo.domain.market import Candle
from robo.domain.strategy import Signal


class Strategy(ABC):
    """Só diz quando comprar ou vender. Risco e execução ficam fora."""

    @abstractmethod
    def on_candle_closed(self, candle: Candle) -> Signal | None: ...
