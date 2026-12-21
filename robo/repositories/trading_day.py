from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from robo.db.query import with_query_timeout
from robo.db.repository import BaseRepository
from robo.models.trading_day import TradingDay


class TradingDayRepository(BaseRepository[TradingDay]):
    def __init__(self, session: AsyncSession):
        super().__init__(session, TradingDay)

    async def get_by_date(self, session_date: date) -> TradingDay | None:
        statement = select(TradingDay).where(TradingDay.session_date == session_date)
        return await with_query_timeout(self.session.scalar(statement))

    async def get_latest(self) -> TradingDay | None:
        statement = select(TradingDay).order_by(TradingDay.session_date.desc()).limit(1)
        return await with_query_timeout(self.session.scalar(statement))
