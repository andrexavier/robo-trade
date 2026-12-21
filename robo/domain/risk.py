from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from robo.core.validation import ValidatedModel


class LockReason(StrEnum):
    TARGET_HIT = "TARGET_HIT"
    LOSS_LIMIT = "LOSS_LIMIT"


class VetoReason(StrEnum):
    LOCKED = "LOCKED"
    INVALID_QUANTITY = "INVALID_QUANTITY"
    BEFORE_FIRST_ENTRY_TIME = "BEFORE_FIRST_ENTRY_TIME"
    POSITION_OPEN = "POSITION_OPEN"
    AFTER_LAST_ENTRY_TIME = "AFTER_LAST_ENTRY_TIME"
    MAX_TRADES = "MAX_TRADES"
    INVALID_STOP = "INVALID_STOP"
    STOP_TOO_WIDE = "STOP_TOO_WIDE"
    WOULD_BREACH_LIMIT = "WOULD_BREACH_LIMIT"


class RiskAction(StrEnum):
    NONE = "NONE"
    FLATTEN_AND_LOCK = "FLATTEN_AND_LOCK"  # bateu meta ou limite: zera e trava até o próximo pregão
    FLATTEN_END_OF_DAY = "FLATTEN_END_OF_DAY"  # horário de zeragem


class RiskConfig(ValidatedModel):
    """Regras do dia, todas configuráveis no painel. Valores em R$; horários no fuso da B3."""

    daily_target: Decimal = Field(Decimal("200"), gt=0)
    daily_loss_limit: Decimal = Field(Decimal("200"), gt=0)
    max_trades_per_day: int = Field(6, ge=1)
    min_stops_per_day: int = Field(3, ge=1)  # um stop precisa caber esse número de vezes no limite
    first_entry_time: time = time(9, 0)
    last_entry_time: time = time(17, 0)
    flatten_time: time = time(17, 40)

    @model_validator(mode="after")
    def _times_in_order(self) -> Self:
        if not self.first_entry_time < self.last_entry_time < self.flatten_time:
            raise ValueError("Horários fora de ordem: primeira entrada < última entrada < zeragem")
        return self

    @property
    def max_stop_loss(self) -> Decimal:
        return self.daily_loss_limit / self.min_stops_per_day


@dataclass
class RiskState:
    """O que precisa sobreviver a um reinício do servidor."""

    session_date: date
    trades_count: int = 0
    # resultado já realizado antes de um reinício do servidor (a corretora simulada recomeça zerada)
    carried_realized_net: Decimal = Decimal("0")
    lock_reason: LockReason | None = None
    locked_at: datetime | None = None

    @property
    def is_locked(self) -> bool:
        return self.lock_reason is not None


@dataclass(frozen=True)
class PnLSnapshot:
    """Resultado do dia num instante, já líquido de custos."""

    realized_net: Decimal
    open_net: Decimal  # posição aberta a preço de mercado, descontando o custo de saída
    position_quantity: int

    @property
    def total(self) -> Decimal:
        return self.realized_net + self.open_net


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: VetoReason | None = None
    message: str = ""

    @classmethod
    def allow(cls) -> "RiskDecision":
        return cls(allowed=True)

    @classmethod
    def veto(cls, reason: VetoReason, message: str) -> "RiskDecision":
        return cls(allowed=False, reason=reason, message=message)
