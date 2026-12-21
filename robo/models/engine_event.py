from datetime import datetime

from sqlalchemy import TIMESTAMP, BigInteger, Enum, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from robo.db.base import BaseModel
from robo.domain.engine import EventType


class EngineEventLog(BaseModel):
    """Log de todas as decisões e ordens do robô."""

    __tablename__ = "engine_event"

    trading_day_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("trading_day.id"), nullable=False, index=True
    )
    time: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    type: Mapped[EventType] = mapped_column(
        Enum(EventType, native_enum=False, length=16), nullable=False
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
