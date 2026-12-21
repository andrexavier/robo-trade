from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from robo.core.validation import ValidatedModel
from robo.domain.enums import Side


class MovingAverageType(StrEnum):
    EMA = "EMA"
    SMA = "SMA"


class MovingAverageCrossConfig(ValidatedModel):
    fast_period: int = Field(9, ge=1)
    slow_period: int = Field(21, ge=2)
    average_type: MovingAverageType = MovingAverageType.EMA

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast_period >= self.slow_period:
            raise ValueError("A média rápida precisa ter período menor que a lenta")
        return self


@dataclass(frozen=True)
class Signal:
    side: Side
    reason: str
