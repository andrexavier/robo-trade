from collections.abc import Iterable, Iterator
from datetime import timedelta
from decimal import Decimal

from robo.domain.enums import Asset
from robo.domain.market import Candle, Tick

TICKS_PER_CANDLE = 4


def candle_path(candle: Candle) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Ordem provável dos preços dentro do candle: vai primeiro ao extremo mais perto da abertura.

    Empate: candle de alta passa pela mínima antes (abertura, mínima, máxima, fechamento).
    """
    to_high = candle.high - candle.open
    to_low = candle.open - candle.low
    low_first = to_low < to_high or (to_low == to_high and candle.close >= candle.open)
    if low_first:
        return (candle.open, candle.low, candle.high, candle.close)
    return (candle.open, candle.high, candle.low, candle.close)


def candles_to_ticks(
    asset: Asset, candles: Iterable[Candle], timeframe: timedelta = timedelta(minutes=1)
) -> Iterator[Tick]:
    """Quatro ticks espalhados pelo candle. Do 2º em diante o caminho é contínuo (o preço
    passou por tudo); a abertura não, porque pode ter pulado em relação ao candle anterior."""
    step = timeframe / TICKS_PER_CANDLE
    for candle in candles:
        volume = max(candle.volume // 4, 1)
        for index, price in enumerate(candle_path(candle)):
            yield Tick(
                asset=asset,
                time=candle.start + step * index,
                price=price,
                volume=volume,
                continuous=index > 0,
            )
