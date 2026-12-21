from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from robo.core.validation import ValidatedModel
from robo.domain.contracts import CONTRACTS
from robo.domain.enums import Asset, Side
from robo.domain.orders import Fill

DEFAULT_STOP_POINTS: dict[Asset, Decimal] = {Asset.WIN: Decimal("150"), Asset.WDO: Decimal("2")}
DEFAULT_TARGET_POINTS: dict[Asset, Decimal] = {Asset.WIN: Decimal("150"), Asset.WDO: Decimal("2")}


class EngineState(StrEnum):
    IDLE = "IDLE"  # ainda não iniciado
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"  # não abre entradas; administra a posição aberta
    STOPPED = "STOPPED"  # zerado e parado pelo usuário; pode iniciar de novo
    LOCKED = "LOCKED"  # bateu meta ou limite; só no próximo pregão


class EventType(StrEnum):
    STATE = "STATE"
    SIGNAL = "SIGNAL"
    VETO = "VETO"
    ORDER = "ORDER"
    FILL = "FILL"
    RISK = "RISK"
    ERROR = "ERROR"


class EngineConfig(ValidatedModel):
    asset: Asset = Asset.WIN
    quantity: int = Field(2, ge=1)
    partial_quantity: int = Field(1, ge=0)  # 0 = sem parcial
    stop_points: Decimal | None = Field(None, gt=0)
    target_points: Decimal | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _defaults_and_partial(self) -> Self:
        if self.partial_quantity >= self.quantity:
            raise ValueError("A parcial precisa ser menor que a quantidade total")
        if self.stop_points is None:
            self.stop_points = DEFAULT_STOP_POINTS[self.asset]
        if self.target_points is None:
            self.target_points = DEFAULT_TARGET_POINTS[self.asset]
        tick = CONTRACTS[self.asset].tick_size
        for name, points in (("stop", self.stop_points), ("alvo", self.target_points)):
            if points % tick != 0:
                raise ValueError(f"O {name} precisa ser múltiplo do tique de {self.asset} ({tick})")
        return self


@dataclass(frozen=True)
class EngineEvent:
    time: datetime
    type: EventType
    message: str


@dataclass
class TradeRecord:
    """Uma operação: da entrada até zerar."""

    id: int
    side: Side
    quantity: int
    entry_price: Decimal
    entry_time: datetime
    reason: str
    stop_order_id: int | None = None
    target_order_id: int | None = None
    partial_done: bool = False
    exit_time: datetime | None = None
    exit_price: Decimal | None = None
    fills: list[Fill] = field(default_factory=list)

    def close(self, time: datetime, price: Decimal | None) -> None:
        self.exit_time = time
        self.exit_price = price

    @property
    def is_open(self) -> bool:
        return self.exit_time is None

    @property
    def result_net(self) -> Decimal:
        return sum((f.realized_pnl - f.fee for f in self.fills), Decimal("0"))
