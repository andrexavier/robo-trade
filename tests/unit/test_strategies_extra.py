from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest

from robo.core.date_utils import B3_TZ
from robo.domain.enums import Side
from robo.domain.market import Candle
from robo.domain.strategy import (
    BollingerConfig,
    DonchianConfig,
    FilterConfig,
    OpeningRangeConfig,
    PullbackConfig,
    RsiConfig,
    Signal,
    StrategyKind,
    StrategySpec,
    TimeWindow,
    VwapPullbackConfig,
)
from robo.services.strategy.bollinger import BollingerStrategy
from robo.services.strategy.donchian import DonchianStrategy
from robo.services.strategy.factory import build_strategy
from robo.services.strategy.filters import FilteredStrategy
from robo.services.strategy.indicators import RelativeStrengthIndex, SessionVwap
from robo.services.strategy.opening_range import OpeningRangeStrategy
from robo.services.strategy.pullback import PullbackStrategy
from robo.services.strategy.rsi import RsiStrategy
from robo.services.strategy.vwap_pullback import VwapPullbackStrategy
from tests.unit.test_engine import ScriptedStrategy

START = datetime(2026, 12, 21, 9, 0, tzinfo=B3_TZ)


def bar(index: int, close, high=None, low=None, open_=None, day: int = 0) -> Candle:
    start = START + timedelta(days=day, minutes=5 * index)
    c = Decimal(str(close))
    return Candle(
        start=start,
        open=Decimal(str(open_)) if open_ is not None else c,
        high=Decimal(str(high)) if high is not None else c,
        low=Decimal(str(low)) if low is not None else c,
        close=c,
        volume=1,
    )


def feed(strategy, candles: list[Candle]) -> list[Signal | None]:
    return [strategy.on_candle_closed(c) for c in candles]


@pytest.mark.unit
class TestIndicators:
    def test_rsi_wilder(self):
        rsi = RelativeStrengthIndex(2)
        assert [rsi.add(Decimal(p)) for p in (10, 9, 8)] == [None, None, Decimal(0)]
        assert rsi.add(Decimal(12)) == Decimal(80)

    def test_vwap_resets_each_session(self):
        vwap = SessionVwap()
        vwap.add(bar(0, 10))
        assert vwap.add(bar(1, 12)) == Decimal(11)
        assert vwap.add(bar(0, 20, day=1)) == Decimal(20)


@pytest.mark.unit
class TestStrategies:
    def test_rsi_leaves_oversold_then_overbought(self):
        strategy = RsiStrategy(RsiConfig(period=2))
        signals = feed(strategy, [bar(i, p) for i, p in enumerate((10, 9, 8, 12, 11))])
        assert signals[:3] == [None, None, None]
        assert signals[3].side is Side.BUY  # IFR 0 -> 80
        assert signals[4].side is Side.SELL  # IFR 80 -> 57

    def test_bollinger_close_back_inside_lower_band(self):
        strategy = BollingerStrategy(BollingerConfig(period=3, width=Decimal(1)))
        signals = feed(strategy, [bar(i, p) for i, p in enumerate((10, 10, 10, 7, 9))])
        assert signals[3] is None  # fechou fora
        assert signals[4].side is Side.BUY  # voltou para dentro

    def test_donchian_breakout(self):
        strategy = DonchianStrategy(DonchianConfig(period=2))
        candles = [bar(0, 10, 11, 9), bar(1, 10, 12, 9), bar(2, 13, 13, 10), bar(3, 8, 10, 8)]
        signals = feed(strategy, candles)
        assert signals[:2] == [None, None]
        assert signals[2].side is Side.BUY
        assert signals[3].side is Side.SELL

    def test_opening_range_one_signal_per_side_per_day(self):
        strategy = OpeningRangeStrategy(OpeningRangeConfig(minutes=10))
        candles = [
            bar(0, 100, 105, 95),
            bar(1, 100, 110, 98),  # faixa: 95 a 110
            bar(2, 111, 112, 100),
            bar(3, 115, 116, 110),
            bar(4, 90, 111, 90),
        ]
        signals = feed(strategy, candles)
        assert signals[:2] == [None, None]
        assert signals[2].side is Side.BUY
        assert signals[3] is None  # já comprou hoje
        assert signals[4].side is Side.SELL
        assert feed(strategy, [bar(0, 200, 200, 200, day=1)]) == [None]  # dia novo, faixa nova

    def test_pullback_touches_fast_average_in_uptrend(self):
        strategy = PullbackStrategy(PullbackConfig(fast_period=2, slow_period=3))
        candles = [bar(0, 10), bar(1, 11), bar(2, 12), bar(3, 13), bar(4, "13.5", 14, 12)]
        signals = feed(strategy, candles)
        assert signals[:4] == [None] * 4
        assert signals[4].side is Side.BUY

    def test_vwap_pullback_after_confirmation(self):
        strategy = VwapPullbackStrategy(VwapPullbackConfig(confirm=2))
        candles = [bar(0, 10), bar(1, 12), bar(2, 13), bar(3, "12.5", 13, 11)]
        signals = feed(strategy, candles)
        assert signals[:3] == [None] * 3
        assert signals[3].side is Side.BUY


@pytest.mark.unit
class TestFilters:
    def _filtered(self, filters: FilterConfig) -> tuple[FilteredStrategy, ScriptedStrategy]:
        inner = ScriptedStrategy()
        return FilteredStrategy(inner, filters), inner

    def test_trend_filter_blocks_signal_against_trend(self):
        strategy, inner = self._filtered(FilterConfig(trend_period=2))
        feed(strategy, [bar(0, 10), bar(1, 12)])  # média 11
        inner.next_signal = Signal(Side.SELL, "contra")
        assert strategy.on_candle_closed(bar(2, 13)) is None
        inner.next_signal = Signal(Side.BUY, "a favor")
        assert strategy.on_candle_closed(bar(3, 14)).side is Side.BUY

    def test_trend_filter_blocks_until_ready(self):
        strategy, inner = self._filtered(FilterConfig(trend_period=5))
        inner.next_signal = Signal(Side.BUY, "cedo")
        assert strategy.on_candle_closed(bar(0, 10)) is None

    def test_vwap_side(self):
        strategy, inner = self._filtered(FilterConfig(vwap_side=True))
        strategy.on_candle_closed(bar(0, 10))
        inner.next_signal = Signal(Side.BUY, "abaixo da vwap")
        assert strategy.on_candle_closed(bar(1, 8)) is None

    def test_skip_windows(self):
        window = TimeWindow(start=time(9, 0), end=time(9, 30))
        strategy, inner = self._filtered(FilterConfig(skip_windows=[window]))
        inner.next_signal = Signal(Side.BUY, "abertura")
        assert strategy.on_candle_closed(bar(1, 10)) is None
        inner.next_signal = Signal(Side.BUY, "depois")
        assert strategy.on_candle_closed(bar(6, 10)).side is Side.BUY


@pytest.mark.unit
class TestFactory:
    @pytest.mark.parametrize("kind", list(StrategyKind))
    def test_builds_every_kind_from_json(self, kind: StrategyKind):
        spec = StrategySpec.model_validate({"strategy": {"kind": kind.value}})
        assert build_strategy(spec) is not None
        assert spec.label

    def test_wraps_with_filters_only_when_needed(self):
        assert not isinstance(build_strategy(StrategySpec()), FilteredStrategy)
        filtered = StrategySpec(filters=FilterConfig(trend_period=200))
        assert isinstance(build_strategy(filtered), FilteredStrategy)
        assert filtered.label == "Cruzamento EMA 9/21 [a favor da EMA 200]"
