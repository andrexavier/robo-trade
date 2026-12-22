from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from robo.domain.enums import Asset


@dataclass(frozen=True)
class Tick:
    asset: Asset
    time: datetime
    price: Decimal
    volume: int
    # True quando o preço passou por todos os níveis entre o tick anterior e este (caminho
    # montado a partir de candles no backtest); False quando pode ter pulado (gap).
    continuous: bool = False


@dataclass
class Candle:
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int

    def update(self, tick: Tick) -> None:
        self.high = max(self.high, tick.price)
        self.low = min(self.low, tick.price)
        self.close = tick.price
        self.volume += tick.volume
