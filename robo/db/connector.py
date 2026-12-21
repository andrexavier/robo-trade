from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from robo.core.settings import settings


def build_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, pool_pre_ping=True)


engine = build_engine(settings.DATABASE_URL)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)
