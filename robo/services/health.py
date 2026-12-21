from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from robo.core.logging import log_error
from robo.repositories.health import HealthRepository
from robo.schemas.health import HealthSchema, HealthStatus


class HealthService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.repository = HealthRepository(session)

    async def check(self) -> HealthSchema:
        try:
            database_ok = await self.repository.ping()
        except HTTPException:
            raise
        except Exception as e:
            log_error(f"Health check failed: {e}")
            # A query cancelada deixa a transação inválida; descarta antes do commit do request.
            await self.session.rollback()
            database_ok = False
        status = HealthStatus.OK if database_ok else HealthStatus.DEGRADED
        return HealthSchema(status=status, database=database_ok)
