from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from robo.core.validation import ValidatedModel
from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset, Side
from robo.domain.risk import LockReason, RiskConfig
from robo.domain.strategy import StrategySpec


class BacktestSettings(ValidatedModel):
    """Tudo o que define uma rodada: estratégia, saídas e regras do dia."""

    asset: Asset
    strategy: StrategySpec = Field(default_factory=StrategySpec)
    engine: EngineConfig
    risk: RiskConfig = Field(default_factory=RiskConfig)
    slippage_ticks: int = Field(1, ge=0)
    # o alvo só executa se o preço passar dele esse número de tiques (encostar não garante a vez)
    limit_through_ticks: int = Field(1, ge=0)

    @property
    def exits_label(self) -> str:
        e = self.engine
        parts = [f"{e.quantity} contr.", f"stop {e.stop_points}"]
        if e.partial_quantity:
            parts.append(f"parcial {e.partial_quantity} em {e.target_points}")
        if e.final_target_points is not None:
            parts.append(f"alvo final {e.final_target_points}")
        if e.trailing_points is not None:
            parts.append(f"stop móvel {e.trailing_points}")
        if e.final_target_points is None and e.trailing_points is None:
            parts.append("resto corre")
        return ", ".join(parts)

    @property
    def risk_label(self) -> str:
        r = self.risk
        return f"meta R$ {r.daily_target}, limite R$ {r.daily_loss_limit}"


@dataclass(frozen=True)
class TradeResult:
    session_date: date
    side: Side
    quantity: int
    entry_time: datetime
    entry_price: Decimal
    exit_time: datetime | None
    exit_price: Decimal | None
    partial_done: bool
    result_net: Decimal
    reason: str


@dataclass(frozen=True)
class DayResult:
    session_date: date
    result_net: Decimal
    trades: int
    lock_reason: LockReason | None


@dataclass(frozen=True)
class BacktestResult:
    trades: list[TradeResult]
    days: list[DayResult]


@dataclass(frozen=True)
class Metrics:
    days: int
    trades: int
    net: float
    win_rate: float  # 0 a 1
    avg_win: float
    avg_loss: float  # negativo
    payoff: float  # ganho médio / perda média
    profit_factor: float  # soma dos ganhos / soma das perdas
    max_drawdown: float  # maior queda do saldo acumulado, em R$ (positivo)
    recovery: float  # net / max_drawdown
    worst_losing_streak: int  # operações perdedoras seguidas
    positive_days: float  # 0 a 1
    best_day: float
    worst_day: float
    target_days: int  # dias que travaram na meta
    loss_limit_days: int  # dias que travaram no limite de perda
