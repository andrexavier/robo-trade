from typing import Annotated

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from starlette.requests import HTTPConnection

from robo.db.manager import ManagedAsyncSession
from robo.schemas.robot import (
    CandleSchema,
    DayConfigSchema,
    EventSchema,
    SpeedSchema,
    StatusSchema,
    TradeSchema,
)
from robo.services.robot import RobotService
from robo.services.runtime import RobotRuntime

router = APIRouter(prefix="/robot", tags=["Robô"])


def get_runtime(connection: HTTPConnection) -> RobotRuntime:
    return connection.app.state.runtime


Runtime = Annotated[RobotRuntime, Depends(get_runtime)]


@router.get("/status")
async def get_status(runtime: Runtime, db_session: ManagedAsyncSession) -> StatusSchema:
    return await RobotService(runtime, db_session).get_status()


@router.put("/config")
async def configure(
    config: DayConfigSchema, runtime: Runtime, db_session: ManagedAsyncSession
) -> StatusSchema:
    return await RobotService(runtime, db_session).configure(config)


@router.post("/start")
async def start(runtime: Runtime, db_session: ManagedAsyncSession) -> StatusSchema:
    return await RobotService(runtime, db_session).start()


@router.post("/pause")
async def pause(runtime: Runtime, db_session: ManagedAsyncSession) -> StatusSchema:
    return await RobotService(runtime, db_session).pause()


@router.post("/flatten")
async def flatten_and_stop(runtime: Runtime, db_session: ManagedAsyncSession) -> StatusSchema:
    return await RobotService(runtime, db_session).flatten_and_stop()


@router.get("/trades")
async def list_trades(runtime: Runtime, db_session: ManagedAsyncSession) -> list[TradeSchema]:
    return await RobotService(runtime, db_session).list_trades()


@router.get("/events")
async def list_events(
    runtime: Runtime,
    db_session: ManagedAsyncSession,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[EventSchema]:
    return await RobotService(runtime, db_session).list_events(limit)


@router.get("/candles")
async def list_candles(runtime: Runtime, db_session: ManagedAsyncSession) -> list[CandleSchema]:
    return RobotService(runtime, db_session).list_candles()


@router.put("/simulation/speed")
async def set_speed(
    body: SpeedSchema, runtime: Runtime, db_session: ManagedAsyncSession
) -> StatusSchema:
    return await RobotService(runtime, db_session).set_speed(body.speed)


@router.post("/simulation/new-day")
async def new_simulated_day(runtime: Runtime, db_session: ManagedAsyncSession) -> StatusSchema:
    return await RobotService(runtime, db_session).new_simulated_day()


@router.websocket("/ws")
async def stream(websocket: WebSocket, runtime: Runtime) -> None:
    """Empurra status (a cada ~0,5 s) e eventos do robô em tempo real."""
    await runtime.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        runtime.disconnect(websocket)
