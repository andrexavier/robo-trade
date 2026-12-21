from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import TIMESTAMP, Boolean, Date, Enum, Integer, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from robo.db.base import BaseModel
from robo.domain.enums import Asset
from robo.domain.risk import LockReason


class TradingDay(BaseModel):
    """Um pregão: configuração do dia e estado que precisa sobreviver a reinícios."""

    __tablename__ = "trading_day"

    session_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    asset: Mapped[Asset] = mapped_column(Enum(Asset, native_enum=False, length=8), nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    engine_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    risk_config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    trades_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    realized_net: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0")
    )
    lock_reason: Mapped[LockReason | None] = mapped_column(
        Enum(LockReason, native_enum=False, length=16), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
