import math
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from robo.domain.backtest import BacktestSettings, Metrics
from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset
from robo.domain.risk import RiskConfig
from robo.domain.strategy import DonchianConfig, FilterConfig, OpeningRangeConfig, StrategySpec
from robo.services.backtest import grid
from robo.services.backtest.data import simulate_history, write_mt5_csv
from robo.services.backtest.optimizer import Optimizer, Run, pick_top, score, split_sessions
from robo.services.backtest.report import write_report

BASE = Metrics(
    days=100,
    trades=60,
    net=1000.0,
    win_rate=0.5,
    avg_win=60,
    avg_loss=-40,
    payoff=1.5,
    profit_factor=1.3,
    max_drawdown=500.0,
    recovery=2.0,
    worst_losing_streak=4,
    positive_days=0.55,
    best_day=200,
    worst_day=-200,
    target_days=5,
    loss_limit_days=3,
)


def run_with(spec: StrategySpec, out_net: float, in_net: float = 1000.0) -> Run:
    settings = BacktestSettings(
        asset=Asset.WIN, engine=EngineConfig(asset=Asset.WIN), strategy=spec
    )
    return Run(settings, replace(BASE, net=in_net), replace(BASE, net=out_net))


@pytest.mark.unit
class TestRanking:
    def test_score_is_net_per_drawdown(self):
        assert score(BASE) == 2.0

    def test_small_sample_is_excluded(self):
        assert score(replace(BASE, trades=20)) == -math.inf
        assert score(replace(BASE, days=400, trades=60)) == -math.inf  # menos de 0,25 por dia

    def test_split_keeps_order(self):
        sessions = [(date(2025, 1, d), []) for d in range(1, 10)]
        first, last = split_sessions(sessions, 1 / 3)
        assert [d.day for d, _ in first] == [1, 2, 3, 4, 5, 6]
        assert [d.day for d, _ in last] == [7, 8, 9]

    def test_split_needs_both_parts(self):
        with pytest.raises(ValueError):
            split_sessions([(date(2025, 1, 1), [])], 1 / 3)

    def test_top_needs_profit_out_of_sample_and_one_per_strategy(self):
        donchian = StrategySpec(strategy=DonchianConfig(period=12))
        orb = StrategySpec(strategy=OpeningRangeConfig(minutes=15))
        finalists = [
            run_with(donchian, out_net=300),
            run_with(donchian, out_net=500),
            run_with(orb, out_net=-10),
        ]
        top = pick_top(finalists)
        assert len(top) == 1
        assert top[0].out_sample.net == 500

    def test_top_skips_small_samples_and_repeats_of_a_family(self):
        donchian = StrategySpec(strategy=DonchianConfig(period=12))
        filtered = StrategySpec(
            strategy=DonchianConfig(period=24), filters=FilterConfig(trend_period=200)
        )
        orb = StrategySpec(strategy=OpeningRangeConfig(minutes=15))
        tiny = run_with(orb, out_net=900)
        tiny = replace(tiny, out_sample=replace(tiny.out_sample, trades=4))
        top = pick_top([run_with(donchian, out_net=300), run_with(filtered, out_net=400), tiny])
        assert [r.settings.strategy for r in top] == [filtered]


@pytest.mark.unit
class TestOptimizerEndToEnd:
    def test_runs_all_stages_and_writes_report(self, tmp_path: Path):
        data = tmp_path / "sim_WIN_M1.csv"
        write_mt5_csv(data, simulate_history(Asset.WIN, date(2025, 1, 2), 9, seed=5))
        specs = [
            StrategySpec(strategy=DonchianConfig(period=6)),
            StrategySpec(strategy=OpeningRangeConfig(minutes=15)),
        ]
        exits = [EngineConfig(asset=Asset.WIN), EngineConfig(asset=Asset.WIN, trailing_points=100)]
        risks = [RiskConfig(), RiskConfig(daily_target=300)]
        with (
            patch.object(grid, "strategy_specs", return_value=specs),
            patch.object(grid, "exit_variants", return_value=exits),
            patch.object(grid, "risk_variants", return_value=risks),
            patch("robo.services.backtest.optimizer.MIN_TRADES_PER_DAY", 0),
            patch("robo.services.backtest.optimizer.score", lambda m: m.net),
        ):
            result = Optimizer(data, Asset.WIN, workers=1, progress=lambda _: None).run()

        assert result.in_sample_days == ("2025-01-02", "2025-01-09")
        assert result.out_sample_days == ("2025-01-10", "2025-01-14")
        assert result.total_runs >= len(specs)
        assert result.baseline.out_sample is not None
        assert all(r.out_sample is not None for r in result.finalists)

        report = write_report(result, data, tmp_path / "reports", "teste")
        text = report.read_text()
        assert "Top 5" in text and "dados simulados" in text.lower()
        assert (tmp_path / "reports" / "backtest_WIN_teste.csv").exists()
