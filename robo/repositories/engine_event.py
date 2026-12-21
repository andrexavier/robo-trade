from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from robo.db.query import with_query_timeout
from robo.db.repository import BaseRepository
from robo.models.engine_event import EngineEventLog


class EngineEventRepository(BaseRepository[EngineEventLog]):
    def __init__(self, session: AsyncSession):
        super().__init__(session, EngineEventLog)

    async def list_recent(self, trading_day_id: int, limit: int) -> Sequence[EngineEventLog]:
        statement = (
            select(EngineEventLog)
            .where(EngineEventLog.trading_day_id == trading_day_id)
            .order_by(EngineEventLog.id.desc())
            .limit(limit)
        )
        return list(await with_query_timeout(self.session.scalars(statement)))
