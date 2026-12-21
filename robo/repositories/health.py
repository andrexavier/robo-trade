from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from robo.db.query import with_query_timeout


class HealthRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def ping(self) -> bool:
        result = await with_query_timeout(self.session.scalar(select(literal(1))))
        return result == 1
