from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from robo.core.date_utils import B3_TZ
from robo.domain.enums import Asset
from robo.domain.market import Candle
from robo.services.backtest.data import (
    DataFormatError,
    business_days,
    detect_timeframe,
    group_by_session,
    load_candles,
    simulate_history,
    write_mt5_csv,
)
from robo.services.backtest.ticks import candle_path, candles_to_ticks


def candle(o, h, low, c, at: datetime | None = None) -> Candle:
    start = at or datetime(2025, 1, 2, 9, 0, tzinfo=B3_TZ)
    return Candle(start, Decimal(o), Decimal(h), Decimal(low), Decimal(c), 8)


@pytest.mark.unit
class TestLoadCandles:
    def test_mt5_export(self, tmp_path: Path):
        path = tmp_path / "win.csv"
        path.write_text(
            "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
            "2025.01.02\t09:01:00\t120005\t120050\t119990\t120020\t350\t1200\t0\n"
            "2025.01.02\t09:00:00\t120000\t120010\t119980\t120005\t300\t1000\t0\n"
        )
        candles = load_candles(path)
        assert [c.start for c in candles] == [
            datetime(2025, 1, 2, 9, 0, tzinfo=B3_TZ),
            datetime(2025, 1, 2, 9, 1, tzinfo=B3_TZ),
        ]
        assert candles[0].close == Decimal("120005")
        assert candles[0].volume == 1000

    def test_tradingview_unix_utc(self, tmp_path: Path):
        path = tmp_path / "tv.csv"
        # 1735819200 = 2025-01-02 12:00 UTC = 09:00 em Brasília
        path.write_text("time,open,high,low,close,Volume\n1735819200,1,2,0.5,1.5,10\n")
        [c] = load_candles(path)
        assert c.start == datetime(2025, 1, 2, 9, 0, tzinfo=B3_TZ)
        assert c.high == Decimal("2")

    def test_tradingview_iso(self, tmp_path: Path):
        path = tmp_path / "tv.csv"
        path.write_text("time,open,high,low,close\n2025-01-02T12:05:00Z,1,2,0.5,1.5\n")
        [c] = load_candles(path)
        assert c.start == datetime(2025, 1, 2, 9, 5, tzinfo=B3_TZ)
        assert c.volume == 0

    def test_unknown_header(self, tmp_path: Path):
        path = tmp_path / "x.csv"
        path.write_text("a,b,c\n1,2,3\n")
        with pytest.raises(DataFormatError):
            load_candles(path)

    def test_round_trip(self, tmp_path: Path):
        original = [candle("100", "110", "95", "105")]
        path = tmp_path / "out.csv"
        write_mt5_csv(path, original)
        assert load_candles(path) == original


@pytest.mark.unit
class TestSimulatedHistory:
    def test_business_days_skip_weekends(self):
        days = list(business_days(date(2025, 1, 3), 3))  # sexta
        assert days == [date(2025, 1, 3), date(2025, 1, 6), date(2025, 1, 7)]

    def test_days_are_chained_and_grouped(self):
        candles = simulate_history(Asset.WIN, date(2025, 1, 2), 2, seed=3)
        sessions = group_by_session(candles)
        assert [d for d, _ in sessions] == [date(2025, 1, 2), date(2025, 1, 3)]
        assert all(len(day) == 540 for _, day in sessions)  # 9h às 18h, 1 minuto
        last_close = sessions[0][1][-1].close
        assert abs(sessions[1][1][0].open - last_close) <= 50  # abre perto de onde fechou

    def test_reproducible(self):
        a = simulate_history(Asset.WDO, date(2025, 1, 2), 1, seed=9)
        b = simulate_history(Asset.WDO, date(2025, 1, 2), 1, seed=9)
        assert a == b


@pytest.mark.unit
class TestTicksFromCandles:
    @pytest.mark.parametrize(
        "ohlc,path",
        [
            (("100", "130", "95", "120"), ("100", "95", "130", "120")),  # mínima mais perto
            (("100", "105", "60", "70"), ("100", "105", "60", "70")),  # máxima mais perto
            (("100", "110", "90", "105"), ("100", "90", "110", "105")),  # empate, alta
            (("100", "110", "90", "95"), ("100", "110", "90", "95")),  # empate, baixa
        ],
    )
    def test_path_visits_closest_extreme_first(self, ohlc, path):
        assert candle_path(candle(*ohlc)) == tuple(Decimal(p) for p in path)

    def test_four_ticks_and_only_open_can_gap(self):
        ticks = list(candles_to_ticks(Asset.WIN, [candle("100", "130", "95", "120")]))
        assert [t.continuous for t in ticks] == [False, True, True, True]
        assert [t.time.second for t in ticks] == [0, 15, 30, 45]
        assert all(t.volume == 2 for t in ticks)


@pytest.mark.unit
class TestTimeframe:
    def _series(self, minutes: int, count: int = 4) -> list[Candle]:
        start = datetime(2025, 1, 2, 9, 0, tzinfo=B3_TZ)
        return [
            candle("1", "1", "1", "1", at=start + timedelta(minutes=minutes * i))
            for i in range(count)
        ]

    @pytest.mark.parametrize("minutes", [1, 5])
    def test_accepts_up_to_five_minutes(self, minutes: int):
        assert detect_timeframe(self._series(minutes)) == timedelta(minutes=minutes)

    def test_rejects_bigger_candles(self):
        with pytest.raises(DataFormatError, match="1 ou 5 minutos"):
            detect_timeframe(self._series(60))

    def test_ticks_spread_over_five_minute_candle(self):
        ticks = list(
            candles_to_ticks(Asset.WIN, self._series(5, count=1), timeframe=timedelta(minutes=5))
        )
        expected = [(0, 0), (1, 15), (2, 30), (3, 45)]
        assert [(t.time.minute, t.time.second) for t in ticks] == expected
