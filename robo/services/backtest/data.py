import csv
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import groupby, pairwise
from pathlib import Path

from robo.core.date_utils import B3_TZ
from robo.domain.enums import Asset
from robo.domain.market import Candle
from robo.services.market.candles import CandleAggregator
from robo.services.market.simulated import SimulatedMarket

MT5_HEADER = ["<DATE>", "<TIME>", "<OPEN>", "<HIGH>", "<LOW>", "<CLOSE>", "<TICKVOL>", "<VOL>"]


class DataFormatError(ValueError):
    """Arquivo de candles num formato que não sabemos ler."""


def load_candles(path: Path) -> list[Candle]:
    """Lê candles exportados do MT5 (Exibir > Símbolos > Barras) ou do TradingView.

    MT5: separado por tab, data 2024.01.02 e hora 09:00:00 no horário do servidor (B3).
    TradingView: colunas time,open,high,low,close[,Volume], time em UNIX ou ISO, em UTC.
    """
    with path.open(newline="", encoding="utf-8-sig") as handle:
        sample = handle.readline()
        handle.seek(0)
        delimiter = "\t" if "\t" in sample else ("," if "," in sample else ";")
        rows = csv.reader(handle, delimiter=delimiter)
        header = [h.strip().lower() for h in next(rows)]
        if "<date>" in header:
            candles = list(_read_mt5(header, rows))
        elif "time" in header:
            candles = list(_read_tradingview(header, rows))
        else:
            raise DataFormatError(f"Cabeçalho não reconhecido em {path.name}: {header}")
    candles.sort(key=lambda c: c.start)
    return candles


def _read_mt5(header: list[str], rows: Iterable[list[str]]) -> Iterator[Candle]:
    col = {name: header.index(name) for name in header}
    volume_col = col.get("<vol>") if "<vol>" in col else col.get("<tickvol>")
    for row in rows:
        if not row:
            continue
        day = datetime.strptime(row[col["<date>"]], "%Y.%m.%d").date()
        moment = time.fromisoformat(row[col["<time>"]]) if "<time>" in col else time(0)
        volume = int(float(row[volume_col])) if volume_col is not None else 0
        yield Candle(
            start=datetime.combine(day, moment, tzinfo=B3_TZ),
            open=Decimal(row[col["<open>"]]),
            high=Decimal(row[col["<high>"]]),
            low=Decimal(row[col["<low>"]]),
            close=Decimal(row[col["<close>"]]),
            volume=volume,
        )


def _read_tradingview(header: list[str], rows: Iterable[list[str]]) -> Iterator[Candle]:
    col = {name: header.index(name) for name in header}
    volume_col = col.get("volume")
    for row in rows:
        if not row:
            continue
        raw = row[col["time"]]
        if raw.replace(".", "").isdigit():
            moment = datetime.fromtimestamp(float(raw), tz=UTC)
        else:
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
        volume = int(float(row[volume_col])) if volume_col is not None and row[volume_col] else 0
        yield Candle(
            start=moment.astimezone(B3_TZ),
            open=Decimal(row[col["open"]]),
            high=Decimal(row[col["high"]]),
            low=Decimal(row[col["low"]]),
            close=Decimal(row[col["close"]]),
            volume=volume,
        )


def write_mt5_csv(path: Path, candles: Iterable[Candle]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, delimiter="\t")
        writer.writerow(MT5_HEADER)
        for c in candles:
            local = c.start.astimezone(B3_TZ)
            writer.writerow(
                [
                    local.strftime("%Y.%m.%d"),
                    local.strftime("%H:%M:%S"),
                    c.open,
                    c.high,
                    c.low,
                    c.close,
                    c.volume,
                    c.volume,
                ]
            )


MAX_TIMEFRAME = timedelta(minutes=5)  # o robô opera no gráfico de 5 minutos


def detect_timeframe(candles: Sequence[Candle]) -> timedelta:
    """Tamanho de candle mais comum entre candles seguidos do mesmo dia."""
    gaps = Counter(
        b.start - a.start
        for a, b in pairwise(candles)
        if a.start.date() == b.start.date() and b.start > a.start
    )
    if not gaps:
        raise DataFormatError("Não deu para descobrir o tamanho dos candles (poucos dados)")
    timeframe = gaps.most_common(1)[0][0]
    if timeframe > MAX_TIMEFRAME:
        raise DataFormatError(
            f"Candles de {timeframe} são grandes demais: exporte em 1 ou 5 minutos"
        )
    return timeframe


def group_by_session(candles: Iterable[Candle]) -> list[tuple[date, list[Candle]]]:
    keyed = groupby(candles, key=lambda c: c.start.astimezone(B3_TZ).date())
    return [(day, list(day_candles)) for day, day_candles in keyed]


def business_days(start: date, count: int) -> Iterator[date]:
    day = start
    produced = 0
    while produced < count:
        if day.weekday() < 5:
            yield day
            produced += 1
        day += timedelta(days=1)


def simulate_history(
    asset: Asset, start: date, days: int, seed: int, timeframe: timedelta = timedelta(minutes=1)
) -> list[Candle]:
    """Pregões simulados encadeados (cada um abre no fechamento do anterior), em candles."""
    candles: list[Candle] = []
    price: Decimal | None = None
    for index, day in enumerate(business_days(start, days)):
        market = SimulatedMarket(asset, day, seed=seed * 100_000 + index, start_price=price)
        aggregator = CandleAggregator(timeframe)
        for tick in market.ticks():
            closed = aggregator.add(tick)
            if closed is not None:
                candles.append(closed)
        if aggregator.current is not None:
            candles.append(aggregator.current)
        price = candles[-1].close
    return candles
