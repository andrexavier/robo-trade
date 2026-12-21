from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from robo.domain.engine import EngineState
from robo.models.engine_event import EngineEventLog
from robo.models.trade import Trade
from robo.repositories.engine_event import EngineEventRepository
from robo.repositories.trade import TradeRepository
from robo.repositories.trading_day import TradingDayRepository
from robo.schemas.robot import (
    CandleSchema,
    DayConfigSchema,
    EventSchema,
    StatusSchema,
    TradeSchema,
)
from robo.services.engine import EngineError
from robo.services.runtime import RobotRuntime, convert_candle

ACTIVE_STATES = (EngineState.RUNNING, EngineState.PAUSED)


def _convert_trade_to_response(trade: Trade) -> TradeSchema:
    return TradeSchema(
        number=trade.number,
        side=trade.side,
        quantity=trade.quantity,
        entry_price=trade.entry_price,
        entry_time=trade.entry_time,
        exit_price=trade.exit_price,
        exit_time=trade.exit_time,
        reason=trade.reason,
        partial_done=trade.partial_done,
        result_net=trade.result_net,
        is_open=trade.exit_time is None,
    )


def _convert_event_to_response(event: EngineEventLog) -> EventSchema:
    return EventSchema(time=event.time, type=event.type, message=event.message)


def _conflict(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)


class RobotService:
    def __init__(self, runtime: RobotRuntime, session: AsyncSession):
        self.runtime = runtime
        self.session = session

    async def get_status(self) -> StatusSchema:
        return await self.runtime.status()

    async def configure(self, config: DayConfigSchema) -> StatusSchema:
        day = await TradingDayRepository(self.session).get_by_id(self.runtime.day_id)
        if day is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Pregão não encontrado"
            )

        engine = self.runtime.engine
        if engine.state is EngineState.LOCKED:
            raise _conflict("Robô travado até o próximo pregão")
        if engine.state in ACTIVE_STATES:
            raise _conflict("Pare o robô antes de mudar a configuração")
        position = await self.runtime.broker.get_position(engine.asset)
        if not position.is_flat:
            raise _conflict("Zere a posição antes de mudar a configuração")
        if config.engine.asset is not engine.asset and day.trades_count > 0:
            raise _conflict("Não dá para trocar de ativo depois de operar no dia")

        day.asset = config.engine.asset
        day.engine_config = config.engine.model_dump(mode="json")
        day.risk_config = config.risk.model_dump(mode="json")
        await TradingDayRepository(self.session).update(day)
        await self.runtime.apply_config(config, day)
        return await self.runtime.status()

    async def start(self) -> StatusSchema:
        try:
            await self.runtime.engine.start()
        except EngineError as e:
            raise _conflict(str(e)) from e
        return await self.runtime.status()

    async def pause(self) -> StatusSchema:
        try:
            await self.runtime.engine.pause()
        except EngineError as e:
            raise _conflict(str(e)) from e
        return await self.runtime.status()

    async def flatten_and_stop(self) -> StatusSchema:
        await self.runtime.engine.flatten_and_stop()
        return await self.runtime.status()

    async def list_trades(self) -> list[TradeSchema]:
        trades = await TradeRepository(self.session).list_by_day(self.runtime.day_id)
        return [_convert_trade_to_response(t) for t in trades]

    async def list_events(self, limit: int) -> list[EventSchema]:
        events = await EngineEventRepository(self.session).list_recent(self.runtime.day_id, limit)
        return [_convert_event_to_response(e) for e in reversed(events)]

    def list_candles(self) -> list[CandleSchema]:
        engine = self.runtime.engine
        candles = [convert_candle(c) for c in engine.candles]
        if engine.aggregator.current is not None:
            candles.append(convert_candle(engine.aggregator.current))
        return candles

    async def set_speed(self, speed: float) -> StatusSchema:
        self.runtime.set_speed(speed)
        return await self.runtime.status()

    async def new_simulated_day(self) -> StatusSchema:
        engine = self.runtime.engine
        if engine.state in ACTIVE_STATES:
            raise _conflict("Pare o robô antes de abrir outro pregão")
        if not (await self.runtime.broker.get_position(engine.asset)).is_flat:
            raise _conflict("Zere a posição antes de abrir outro pregão")
        await self.runtime.new_simulated_day()
        return await self.runtime.status()
