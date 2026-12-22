from robo.domain.backtest import BacktestResult, Metrics
from robo.domain.risk import LockReason


def compute_metrics(result: BacktestResult) -> Metrics:
    results = [float(t.result_net) for t in result.trades]
    wins = [r for r in results if r > 0]
    losses = [r for r in results if r <= 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses)

    equity = peak = drawdown = 0.0
    streak = worst_streak = 0
    for r in results:
        equity += r
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        streak = streak + 1 if r <= 0 else 0
        worst_streak = max(worst_streak, streak)

    day_results = [float(d.result_net) for d in result.days]
    net = sum(results)
    avg_win = gross_win / len(wins) if wins else 0.0
    avg_loss = -gross_loss / len(losses) if losses else 0.0
    return Metrics(
        days=len(result.days),
        trades=len(results),
        net=round(net, 2),
        win_rate=len(wins) / len(results) if results else 0.0,
        avg_win=round(avg_win, 2),
        avg_loss=round(avg_loss, 2),
        payoff=round(avg_win / -avg_loss, 2) if avg_loss else 0.0,
        profit_factor=round(gross_win / gross_loss, 2) if gross_loss else 0.0,
        max_drawdown=round(drawdown, 2),
        recovery=round(net / drawdown, 2) if drawdown else 0.0,
        worst_losing_streak=worst_streak,
        positive_days=(
            sum(1 for d in day_results if d > 0) / len(day_results) if day_results else 0.0
        ),
        best_day=max(day_results, default=0.0),
        worst_day=min(day_results, default=0.0),
        target_days=sum(1 for d in result.days if d.lock_reason is LockReason.TARGET_HIT),
        loss_limit_days=sum(1 for d in result.days if d.lock_reason is LockReason.LOSS_LIMIT),
    )
