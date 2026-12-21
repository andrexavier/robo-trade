from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from robo.core.validation import ValidatedModel
from robo.domain.engine import EngineConfig, EngineState, EventType
from robo.domain.enums import Side
from robo.domain.risk import LockReason, RiskConfig


class DayConfigSchema(ValidatedModel):
    engine: EngineConfig = Field(default_factory=EngineConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)


class SpeedSchema(ValidatedModel):
    speed: float = Field(gt=0, le=3600, description="Segundos de pregão por segundo real")


class CandleSchema(ValidatedModel):
    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


class StatusSchema(ValidatedModel):
    state: EngineState
    session_date: date
    simulated: bool
    market_open: bool
    market_time: datetime | None
    speed: float | None
    last_price: Decimal | None
    position_quantity: int
    average_price: Decimal | None
    realized_net: Decimal
    open_net: Decimal
    total: Decimal
    target_progress: float = Field(description="0 a 1: quanto da meta já foi atingido")
    loss_progress: float = Field(description="0 a 1: quanto do limite de perda já foi usado")
    lock_reason: LockReason | None
    trades_count: int
    config: DayConfigSchema
    current_candle: CandleSchema | None


class TradeSchema(ValidatedModel):
    number: int
    side: Side
    quantity: int
    entry_price: Decimal
    entry_time: datetime
    exit_price: Decimal | None
    exit_time: datetime | None
    reason: str
    partial_done: bool
    result_net: Decimal
    is_open: bool


class EventSchema(ValidatedModel):
    time: datetime
    type: EventType
    message: str
