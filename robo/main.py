from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI

from robo.core.logging import log_info
from robo.db.connector import engine
from robo.db.manager import get_db_manager
from robo.routers import health_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    log_info("Robô iniciando")
    yield
    await engine.dispose()
    log_info("Robô encerrado")


# Auth entra aqui quando o painel for para a VPS (próxima fase).
keyed_router = APIRouter(dependencies=[Depends(get_db_manager)])
keyed_router.include_router(health_router)

app = FastAPI(title="Robô de Trade", lifespan=lifespan)
app.include_router(keyed_router)
