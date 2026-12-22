from dataclasses import dataclass
from datetime import time
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from robo.core.validation import ValidatedModel
from robo.domain.enums import Side


class MovingAverageType(StrEnum):
    EMA = "EMA"
    SMA = "SMA"


class StrategyKind(StrEnum):
    MA_CROSS = "MA_CROSS"
    OPENING_RANGE = "OPENING_RANGE"
    PULLBACK = "PULLBACK"
    VWAP_PULLBACK = "VWAP_PULLBACK"
    BOLLINGER = "BOLLINGER"
    RSI = "RSI"
    DONCHIAN = "DONCHIAN"


class MovingAverageCrossConfig(ValidatedModel):
    """Compra no cruzamento da rápida para cima; vende no cruzamento para baixo."""

    kind: Literal[StrategyKind.MA_CROSS] = StrategyKind.MA_CROSS
    fast_period: int = Field(9, ge=1)
    slow_period: int = Field(21, ge=2)
    average_type: MovingAverageType = MovingAverageType.EMA

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast_period >= self.slow_period:
            raise ValueError("A média rápida precisa ter período menor que a lenta")
        return self

    @property
    def label(self) -> str:
        return f"Cruzamento {self.average_type} {self.fast_period}/{self.slow_period}"


class OpeningRangeConfig(ValidatedModel):
    """Rompimento da máxima ou da mínima dos primeiros minutos do pregão."""

    kind: Literal[StrategyKind.OPENING_RANGE] = StrategyKind.OPENING_RANGE
    minutes: int = Field(30, ge=5)

    @property
    def label(self) -> str:
        return f"Rompimento da abertura {self.minutes} min"


class PullbackConfig(ValidatedModel):
    """Em tendência (rápida acima da lenta), compra quando o preço recua até a rápida e volta."""

    kind: Literal[StrategyKind.PULLBACK] = StrategyKind.PULLBACK
    fast_period: int = Field(9, ge=1)
    slow_period: int = Field(21, ge=2)

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast_period >= self.slow_period:
            raise ValueError("A média rápida precisa ter período menor que a lenta")
        return self

    @property
    def label(self) -> str:
        return f"Recuo na EMA {self.fast_period} (tendência {self.fast_period}/{self.slow_period})"


class VwapPullbackConfig(ValidatedModel):
    """Depois de `confirm` candles do mesmo lado da VWAP, entra no toque nela a favor."""

    kind: Literal[StrategyKind.VWAP_PULLBACK] = StrategyKind.VWAP_PULLBACK
    confirm: int = Field(3, ge=1)

    @property
    def label(self) -> str:
        return f"Recuo na VWAP ({self.confirm} candles de confirmação)"


class BollingerConfig(ValidatedModel):
    """Reversão: fechou fora da banda e voltou para dentro."""

    kind: Literal[StrategyKind.BOLLINGER] = StrategyKind.BOLLINGER
    period: int = Field(20, ge=2)
    width: Decimal = Field(Decimal("2"), gt=0)

    @property
    def label(self) -> str:
        return f"Reversão Bollinger {self.period}/{self.width}"


class RsiConfig(ValidatedModel):
    """Reversão: IFR sai da região de sobrevenda (compra) ou sobrecompra (venda)."""

    kind: Literal[StrategyKind.RSI] = StrategyKind.RSI
    period: int = Field(14, ge=2)
    oversold: Decimal = Field(Decimal("30"), gt=0, lt=50)
    overbought: Decimal = Field(Decimal("70"), gt=50, lt=100)

    @property
    def label(self) -> str:
        return f"Reversão IFR {self.period} ({self.oversold}/{self.overbought})"


class DonchianConfig(ValidatedModel):
    """Rompimento da máxima ou da mínima dos últimos `period` candles."""

    kind: Literal[StrategyKind.DONCHIAN] = StrategyKind.DONCHIAN
    period: int = Field(24, ge=2)

    @property
    def label(self) -> str:
        return f"Rompimento de {self.period} candles"


StrategyConfig = Annotated[
    MovingAverageCrossConfig
    | OpeningRangeConfig
    | PullbackConfig
    | VwapPullbackConfig
    | BollingerConfig
    | RsiConfig
    | DonchianConfig,
    Field(discriminator="kind"),
]


class TimeWindow(ValidatedModel):
    start: time
    end: time

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start >= self.end:
            raise ValueError("Janela de horário com início depois do fim")
        return self


AVOID_OPEN_AND_LUNCH = (
    TimeWindow(start=time(9, 0), end=time(9, 30)),
    TimeWindow(start=time(12, 0), end=time(13, 30)),
)


class FilterConfig(ValidatedModel):
    """Filtros que descartam sinais da estratégia; todos opcionais."""

    trend_period: int | None = Field(None, ge=2)  # só a favor da EMA longa (ex.: 200)
    vwap_side: bool = False  # compra só acima da VWAP; venda só abaixo
    skip_windows: list[TimeWindow] = Field(default_factory=list)  # sem sinais nesses horários

    @property
    def label(self) -> str:
        parts = []
        if self.trend_period:
            parts.append(f"a favor da EMA {self.trend_period}")
        if self.vwap_side:
            parts.append("lado da VWAP")
        if self.skip_windows:
            parts.append("sem abertura/almoço" if self._is_default_windows() else "janelas")
        return " + ".join(parts)

    def _is_default_windows(self) -> bool:
        return tuple(self.skip_windows) == AVOID_OPEN_AND_LUNCH


class StrategySpec(ValidatedModel):
    strategy: StrategyConfig = Field(default_factory=MovingAverageCrossConfig)
    filters: FilterConfig = Field(default_factory=FilterConfig)

    @property
    def label(self) -> str:
        filters = self.filters.label
        return f"{self.strategy.label} [{filters}]" if filters else self.strategy.label


@dataclass(frozen=True)
class Signal:
    side: Side
    reason: str
