from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from robo.db.query import with_query_timeout
from robo.db.repository import BaseRepository
from robo.models.trade import Trade


class TradeRepository(BaseRepository[Trade]):
    def __init__(self, session: AsyncSession):
        super().__init__(session, Trade)

    async def list_by_day(self, trading_day_id: int) -> Sequence[Trade]:
        statement = (
            select(Trade).where(Trade.trading_day_id == trading_day_id).order_by(Trade.number)
        )
        return list(await with_query_timeout(self.session.scalars(statement)))

    async def list_open_by_day(self, trading_day_id: int) -> Sequence[Trade]:
        statement = select(Trade).where(
            Trade.trading_day_id == trading_day_id, Trade.exit_time.is_(None)
        )
        return list(await with_query_timeout(self.session.scalars(statement)))

    async def get_by_number(self, trading_day_id: int, number: int) -> Trade | None:
        statement = select(Trade).where(
            Trade.trading_day_id == trading_day_id, Trade.number == number
        )
        return await with_query_timeout(self.session.scalar(statement))
