from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from robo.db.base import BaseModel
from robo.domain.enums import Side


class Trade(BaseModel):
    __tablename__ = "trade"
    __table_args__ = (UniqueConstraint("trading_day_id", "number", name="uq_trade_day_number"),)

    trading_day_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("trading_day.id"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    side: Mapped[Side] = mapped_column(Enum(Side, native_enum=False, length=8), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    entry_time: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    exit_time: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    partial_done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result_net: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0")
    )
