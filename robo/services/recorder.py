import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robo.core.logging import log_error
from robo.domain.engine import EngineEvent, TradeRecord
from robo.models.engine_event import EngineEventLog
from robo.models.trade import Trade
from robo.repositories.engine_event import EngineEventRepository
from robo.repositories.trade import TradeRepository
from robo.repositories.trading_day import TradingDayRepository
from robo.services.engine import TradingEngine

RETRY_ATTEMPTS = 3
RETRY_DELAY = 0.2  # segundos, crescendo a cada tentativa


class EngineRecorder:
    """Grava cada evento do motor, as operações e o estado de risco do dia."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        trading_day_id: int,
        engine: TradingEngine,
    ):
        self.session_factory = session_factory
        self.trading_day_id = trading_day_id
        self.engine = engine
        engine.add_event_listener(self.on_event)

    async def on_event(self, event: EngineEvent) -> None:
        """Tenta algumas vezes: a trava do dia depende desta gravação."""
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            try:
                await self._save(event)
                return
            except Exception as e:
                log_error(f"Recorder attempt {attempt} failed: {e}")
                if attempt == RETRY_ATTEMPTS:
                    raise
                await asyncio.sleep(RETRY_DELAY * attempt)

    async def _save(self, event: EngineEvent) -> None:
        async with self.session_factory() as session, session.begin():
            await EngineEventRepository(session).create(
                EngineEventLog(
                    trading_day_id=self.trading_day_id,
                    time=event.time,
                    type=event.type,
                    message=event.message,
                )
            )
            await self._save_trades(session)
            await self._save_day_state(session)

    async def _save_trades(self, session: AsyncSession) -> None:
        repository = TradeRepository(session)
        for record in self.engine.trades:
            trade = await repository.get_by_number(self.trading_day_id, record.id)
            if trade is None:
                await repository.create(self._new_trade(record))
                continue
            trade.exit_price = record.exit_price
            trade.exit_time = record.exit_time
            trade.partial_done = record.partial_done
            trade.result_net = record.result_net
            await repository.update(trade)

    def _new_trade(self, record: TradeRecord) -> Trade:
        return Trade(
            trading_day_id=self.trading_day_id,
            number=record.id,
            side=record.side,
            quantity=record.quantity,
            entry_price=record.entry_price,
            entry_time=record.entry_time,
            exit_price=record.exit_price,
            exit_time=record.exit_time,
            reason=record.reason[:200],
            partial_done=record.partial_done,
            result_net=record.result_net,
        )

    async def _save_day_state(self, session: AsyncSession) -> None:
        repository = TradingDayRepository(session)
        day = await repository.get_by_id(self.trading_day_id)
        if day is None:
            return
        state = self.engine.risk.state
        position = await self.engine.broker.get_position(self.engine.asset)
        day.trades_count = state.trades_count
        day.realized_net = state.carried_realized_net + position.realized_net
        day.lock_reason = state.lock_reason
        day.locked_at = state.locked_at
        await repository.update(day)
