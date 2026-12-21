from fastapi import APIRouter

from robo.db.manager import ManagedAsyncSession
from robo.schemas.health import HealthSchema
from robo.services.health import HealthService

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("")
async def get_health(db_session: ManagedAsyncSession) -> HealthSchema:
    return await HealthService(db_session).check()
