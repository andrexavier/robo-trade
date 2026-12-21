from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

import robo.models  # noqa: F401  registra os modelos no metadata
from robo.core.settings import settings
from robo.db.base import BaseModel
from robo.db.connector import build_engine
from robo.db.manager import DBManager, get_db_manager
from robo.main import app


class RollbackDBManager:
    """Cada teste roda dentro de uma transação desfeita no final."""

    def __init__(self, connection: AsyncConnection):
        self.session_factory = async_sessionmaker(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        self._session: AsyncSession | None = None

    def get_session(self) -> AsyncSession:
        if self._session is None:
            self._session = self.session_factory()
        return self._session

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()


@pytest.fixture(scope="session")
async def test_engine() -> AsyncGenerator[AsyncEngine, None]:
    if not settings.TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL não configurado")
    engine = build_engine(settings.TEST_DATABASE_URL)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all)
        await connection.run_sync(BaseModel.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def test_db_manager(test_engine: AsyncEngine) -> AsyncGenerator[RollbackDBManager, None]:
    async with test_engine.connect() as connection:
        transaction = await connection.begin()
        manager = RollbackDBManager(connection)
        yield manager
        await manager.close()
        await transaction.rollback()


@pytest.fixture
async def test_client(test_db_manager: RollbackDBManager) -> AsyncGenerator[AsyncClient, None]:
    async def _override_db_manager() -> AsyncGenerator[DBManager, None]:
        manager = DBManager(test_db_manager.session_factory)
        try:
            yield manager
        finally:
            await manager.cleanup()

    app.dependency_overrides[get_db_manager] = _override_db_manager
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()
