from datetime import date, datetime
from decimal import Decimal

import pytest

from robo.core.date_utils import B3_TZ
from robo.domain.backtest import BacktestResult, BacktestSettings, DayResult, TradeResult
from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset, Side
from robo.domain.risk import LockReason
from robo.domain.strategy import DonchianConfig, StrategySpec
from robo.services.backtest.data import group_by_session, simulate_history
from robo.services.backtest.metrics import compute_metrics
from robo.services.backtest.runner import run_backtest


def trade(result: str, day: int = 2) -> TradeResult:
    moment = datetime(2025, 1, day, 10, 0, tzinfo=B3_TZ)
    return TradeResult(
        date(2025, 1, day),
        Side.BUY,
        2,
        moment,
        Decimal(1),
        moment,
        Decimal(1),
        False,
        Decimal(result),
        "teste",
    )


@pytest.mark.unit
class TestMetrics:
    def test_summary(self):
        trades = [trade("100"), trade("-50"), trade("-30"), trade("80", day=3)]
        days = [
            DayResult(date(2025, 1, 2), Decimal("20"), 3, None),
            DayResult(date(2025, 1, 3), Decimal("80"), 1, LockReason.TARGET_HIT),
        ]
        m = compute_metrics(BacktestResult(trades, days))
        assert m.net == 100
        assert m.trades == 4
        assert m.win_rate == 0.5
        assert m.avg_win == 90 and m.avg_loss == -40
        assert m.payoff == 2.25
        assert m.profit_factor == 2.25
        assert m.max_drawdown == 80  # pico 100 -> fundo 20
        assert m.recovery == 1.25
        assert m.worst_losing_streak == 2
        assert m.positive_days == 1.0
        assert m.target_days == 1 and m.loss_limit_days == 0

    def test_empty(self):
        m = compute_metrics(BacktestResult([], []))
        assert m.trades == 0 and m.net == 0 and m.recovery == 0


@pytest.fixture(scope="module")
def sessions():
    return group_by_session(simulate_history(Asset.WIN, date(2025, 1, 2), 5, seed=11))


@pytest.mark.unit
class TestRunBacktest:
    @pytest.mark.parametrize(
        "engine",
        [
            EngineConfig(asset=Asset.WIN),
            EngineConfig(asset=Asset.WIN, trailing_points=Decimal("100")),
            EngineConfig(asset=Asset.WIN, partial_quantity=0, final_target_points=Decimal("150")),
        ],
    )
    async def test_day_invariants(self, sessions, engine: EngineConfig):
        settings = BacktestSettings(
            asset=Asset.WIN, engine=engine, strategy=StrategySpec(strategy=DonchianConfig(period=6))
        )
        result = await run_backtest(sessions, settings)

        assert len(result.days) == 5
        assert result.trades, "a estratégia deveria operar em 5 dias"
        for day in result.days:
            day_trades = [t for t in result.trades if t.session_date == day.session_date]
            assert day.result_net == sum((t.result_net for t in day_trades), Decimal("0"))
            assert day.trades <= settings.risk.max_trades_per_day
            # o limite pode ser ultrapassado só pelo escorregamento de uma saída
            assert day.result_net > -(settings.risk.daily_loss_limit + 20)
        for t in result.trades:
            assert t.exit_time is not None
            assert t.entry_time.astimezone(B3_TZ).time() < settings.risk.last_entry_time
            assert t.exit_time.astimezone(B3_TZ).time() <= settings.risk.flatten_time

    async def test_reproducible(self, sessions):
        settings = BacktestSettings(asset=Asset.WIN, engine=EngineConfig(asset=Asset.WIN))
        a = compute_metrics(await run_backtest(sessions, settings))
        b = compute_metrics(await run_backtest(sessions, settings))
        assert a == b
