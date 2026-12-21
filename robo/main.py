from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from robo.core.logging import log_info
from robo.db.connector import async_session_factory, engine
from robo.db.manager import get_db_manager
from robo.routers import health_router, robot_router
from robo.services.runtime import RobotRuntime

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    log_info("Robô iniciando")
    runtime = RobotRuntime(async_session_factory)
    await runtime.startup()
    app.state.runtime = runtime
    yield
    await runtime.shutdown()
    await engine.dispose()
    log_info("Robô encerrado")


# Auth entra aqui quando o painel for para a VPS (próxima fase).
keyed_router = APIRouter(dependencies=[Depends(get_db_manager)])
keyed_router.include_router(health_router)
keyed_router.include_router(robot_router)

app = FastAPI(title="Robô de Trade", lifespan=lifespan)
app.include_router(keyed_router)
# Painel por último: as rotas da API têm prioridade sobre os arquivos estáticos.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
