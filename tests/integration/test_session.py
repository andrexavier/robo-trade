from collections.abc import AsyncGenerator

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, status
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from robo.db.manager import DBManager, ManagedAsyncSession, get_db_manager
from tests.conftest import RollbackDBManager

router = APIRouter(prefix="/probe")


@router.post("/write")
async def write_ok(db_session: ManagedAsyncSession) -> None:
    await db_session.execute(text("CREATE TEMP TABLE IF NOT EXISTS probe (v int)"))
    await db_session.execute(text("INSERT INTO probe VALUES (1)"))


@router.post("/fail")
async def write_and_fail(db_session: ManagedAsyncSession) -> None:
    await db_session.execute(text("CREATE TEMP TABLE IF NOT EXISTS probe (v int)"))
    await db_session.execute(text("INSERT INTO probe VALUES (2)"))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="boom")


@pytest.fixture
async def probe_client(test_db_manager: RollbackDBManager) -> AsyncGenerator[AsyncClient, None]:
    async def _override_db_manager() -> AsyncGenerator[DBManager, None]:
        manager = DBManager(test_db_manager.session_factory)
        try:
            yield manager
        finally:
            await manager.cleanup()

    probe_app = FastAPI()
    probe_app.include_router(router)
    probe_app.dependency_overrides[get_db_manager] = _override_db_manager
    transport = ASGITransport(app=probe_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.integration
class TestManagedSession:
    async def test_commits_on_success_and_rolls_back_on_error(
        self, probe_client: AsyncClient, test_db_manager: RollbackDBManager
    ):
        ok = await probe_client.post("/probe/write")
        assert ok.status_code == status.HTTP_200_OK

        failed = await probe_client.post("/probe/fail")
        assert failed.status_code == status.HTTP_400_BAD_REQUEST

        session = test_db_manager.get_session()
        values = (await session.scalars(text("SELECT v FROM probe ORDER BY v"))).all()
        assert values == [1]
