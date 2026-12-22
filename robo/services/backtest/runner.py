from collections.abc import Sequence
from datetime import date, timedelta

from robo.domain.backtest import BacktestResult, BacktestSettings, DayResult, TradeResult
from robo.domain.contracts import CONTRACTS
from robo.domain.engine import TradeRecord
from robo.domain.market import Candle
from robo.domain.risk import RiskState
from robo.services.backtest.data import detect_timeframe
from robo.services.backtest.ticks import candles_to_ticks
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.risk.manager import RiskManager
from robo.services.strategy.base import Strategy
from robo.services.strategy.factory import build_strategy

Session = tuple[date, list[Candle]]


def _convert_trade(session_date: date, trade: TradeRecord) -> TradeResult:
    return TradeResult(
        session_date=session_date,
        side=trade.side,
        quantity=trade.quantity,
        entry_time=trade.entry_time,
        entry_price=trade.entry_price,
        exit_time=trade.exit_time,
        exit_price=trade.exit_price,
        partial_done=trade.partial_done,
        result_net=trade.result_net,
        reason=trade.reason,
    )


async def _run_session(
    session: Session, settings: BacktestSettings, strategy: Strategy, timeframe: timedelta
) -> tuple[DayResult, list[TradeResult]]:
    """Um pregão com o motor, o gestor de risco e a corretora simulada de verdade."""
    session_date, candles = session
    spec = CONTRACTS[settings.asset]
    broker = SimulatedBroker(settings.slippage_ticks, settings.limit_through_ticks)
    risk = RiskManager(
        settings.risk, spec, RiskState(session_date=session_date), settings.slippage_ticks
    )
    engine = TradingEngine(settings.engine, broker, risk, strategy)
    started = False
    for tick in candles_to_ticks(settings.asset, candles, timeframe):
        await broker.on_tick(tick)
        if not started:
            await engine.start()
            started = True
        await engine.handle_tick(tick)
    if started:
        await engine.flatten_and_stop()  # dado acabou antes da zeragem: fecha no último preço
        # o último candle do dia só fecharia com o primeiro tick do dia seguinte
        if engine.aggregator.current is not None:
            strategy.on_candle_closed(engine.aggregator.current)

    position = await broker.get_position(settings.asset)
    day = DayResult(
        session_date=session_date,
        result_net=position.realized_net,
        trades=len(engine.trades),
        lock_reason=risk.state.lock_reason,
    )
    return day, [_convert_trade(session_date, t) for t in engine.trades]


async def run_backtest(sessions: Sequence[Session], settings: BacktestSettings) -> BacktestResult:
    """A estratégia atravessa os dias (médias continuam do pregão anterior, como no gráfico)."""
    strategy = build_strategy(settings.strategy)
    timeframe = detect_timeframe([c for _, candles in sessions[:5] for c in candles])
    days: list[DayResult] = []
    trades: list[TradeResult] = []
    for session in sessions:
        day, day_trades = await _run_session(session, settings, strategy, timeframe)
        days.append(day)
        trades.extend(day_trades)
    return BacktestResult(trades=trades, days=days)
