from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.exc import DisconnectionError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robo.core.logging import log_error
from robo.db.connector import async_session_factory


class DBConnectionError(Exception):
    pass


class DBManager:
    """Uma sessão por request, fechada no fim."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] = async_session_factory):
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    def get_session(self) -> AsyncSession:
        if self._session is None:
            self._session = self._session_factory()
        return self._session

    async def cleanup(self) -> None:
        if self._session is None:
            return
        try:
            if self._session.in_transaction():
                await self._session.rollback()
            await self._session.close()
        except Exception as e:
            log_error(f"Error cleaning up session: {e}")
        finally:
            self._session = None


async def get_db_manager() -> AsyncGenerator[DBManager, None]:
    db_manager = DBManager()
    try:
        yield db_manager
    finally:
        await db_manager.cleanup()


async def get_managed_session(
    db_manager: Annotated[DBManager, Depends(get_db_manager)],
) -> AsyncGenerator[AsyncSession, None]:
    """Dono da transação do request: commit no sucesso, rollback em qualquer erro."""
    session = db_manager.get_session()
    try:
        yield session
        await session.commit()
    except (DisconnectionError, OperationalError) as e:
        await session.rollback()
        raise DBConnectionError("DB connection failed") from e
    except Exception:
        await session.rollback()
        raise


ManagedAsyncSession = Annotated[AsyncSession, Depends(get_managed_session)]
