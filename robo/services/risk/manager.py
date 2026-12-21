from datetime import date, datetime
from decimal import Decimal

from robo.core.date_utils import B3_TZ
from robo.core.settings import settings
from robo.domain.contracts import ContractSpec, to_money
from robo.domain.enums import Side
from robo.domain.orders import Position
from robo.domain.risk import (
    LockReason,
    PnLSnapshot,
    RiskAction,
    RiskConfig,
    RiskDecision,
    RiskState,
    VetoReason,
)


def to_b3(now: datetime) -> datetime:
    """Horário sem fuso seria lido no fuso da máquina (UTC na VPS): melhor falhar."""
    if now.tzinfo is None:
        raise ValueError("Horário sem fuso; converter para aware na borda (MT5, backtest)")
    return now.astimezone(B3_TZ)


def build_snapshot(
    position: Position,
    last_price: Decimal,
    spec: ContractSpec,
    slippage_ticks: int = settings.SLIPPAGE_TICKS,
) -> PnLSnapshot:
    open_net = Decimal("0")
    if not position.is_flat:
        quantity = abs(position.quantity)
        direction = 1 if position.quantity > 0 else -1
        points = (last_price - position.average_price) * direction
        gross = spec.points_to_money(points, quantity)
        exit_cost = to_money(spec.fee_per_contract * quantity) + to_money(
            spec.tick_value * slippage_ticks * quantity
        )
        open_net = gross - exit_cost
    return PnLSnapshot(
        realized_net=position.realized_net,
        open_net=open_net,
        position_quantity=position.quantity,
    )


class RiskManager:
    """Separado da estratégia e com poder de veto sobre qualquer entrada.

    Trava ao bater meta ou limite (realizado + aberto) e só libera no próximo pregão.
    """

    def __init__(
        self,
        config: RiskConfig,
        spec: ContractSpec,
        state: RiskState,
        slippage_ticks: int = settings.SLIPPAGE_TICKS,
    ):
        self.config = config
        self.spec = spec
        self.state = state
        self.slippage_ticks = slippage_ticks

    def _session_date(self, now: datetime) -> date:
        return to_b3(now).date()

    def _roll_session(self, now: datetime) -> None:
        """Pregão novo zera o contador e solta a trava do dia anterior (no mesmo objeto)."""
        today = self._session_date(now)
        if today > self.state.session_date:
            self.state.session_date = today
            self.state.trades_count = 0
            self.state.carried_realized_net = Decimal("0")
            self.state.lock_reason = None
            self.state.locked_at = None

    def trade_risk(self, quantity: int, stop_points: Decimal) -> Decimal:
        """Custo de ser estopado: distância + custos de ida e volta + escorregamento nos dois."""
        stop = self.spec.points_to_money(stop_points, quantity)
        fees = to_money(self.spec.fee_per_contract * quantity * 2)
        slippage = to_money(self.spec.tick_value * self.slippage_ticks * quantity * 2)
        return stop + fees + slippage

    def is_locked(self, now: datetime) -> bool:
        self._roll_session(now)
        return self.state.is_locked

    def approve_entry(
        self,
        now: datetime,
        side: Side,
        quantity: int,
        entry_price: Decimal,
        stop_price: Decimal,
        snapshot: PnLSnapshot,
    ) -> RiskDecision:
        """Aprovar já reserva a operação, para um segundo sinal não passar antes da execução."""
        decision = self._check_entry(now, side, quantity, entry_price, stop_price, snapshot)
        if decision.allowed:
            self.state.trades_count += 1
        return decision

    def _check_entry(
        self,
        now: datetime,
        side: Side,
        quantity: int,
        entry_price: Decimal,
        stop_price: Decimal,
        snapshot: PnLSnapshot,
    ) -> RiskDecision:
        self._roll_session(now)
        local_time = to_b3(now).time()
        self.lock_if_limits_hit(now, snapshot)

        if self.state.is_locked:
            return RiskDecision.veto(VetoReason.LOCKED, f"Robô travado: {self.state.lock_reason}")
        if snapshot.position_quantity != 0:
            return RiskDecision.veto(VetoReason.POSITION_OPEN, "Já existe posição aberta")
        if quantity <= 0:
            return RiskDecision.veto(VetoReason.INVALID_QUANTITY, "Quantidade precisa ser positiva")
        if local_time < self.config.first_entry_time:
            return RiskDecision.veto(
                VetoReason.BEFORE_FIRST_ENTRY_TIME,
                f"Antes do horário mínimo de entrada ({self.config.first_entry_time})",
            )
        if local_time >= self.config.last_entry_time:
            return RiskDecision.veto(
                VetoReason.AFTER_LAST_ENTRY_TIME,
                f"Depois do horário máximo de entrada ({self.config.last_entry_time})",
            )
        if self.state.trades_count >= self.config.max_trades_per_day:
            return RiskDecision.veto(
                VetoReason.MAX_TRADES,
                f"Limite de {self.config.max_trades_per_day} operações no dia",
            )

        if self.spec.round_to_tick(stop_price) != stop_price:
            return RiskDecision.veto(VetoReason.INVALID_STOP, "Stop fora do tique do contrato")
        stop_points = (entry_price - stop_price) * side.sign
        if stop_points < self.spec.tick_size:
            return RiskDecision.veto(VetoReason.INVALID_STOP, "Stop do lado errado da entrada")

        trade_risk = self.trade_risk(quantity, stop_points)
        if trade_risk > self.config.max_stop_loss:
            return RiskDecision.veto(
                VetoReason.STOP_TOO_WIDE,
                f"Stop de R$ {trade_risk} passa de R$ {to_money(self.config.max_stop_loss)} "
                f"(limite diário / {self.config.min_stops_per_day})",
            )
        if snapshot.total - trade_risk <= -self.config.daily_loss_limit:
            return RiskDecision.veto(
                VetoReason.WOULD_BREACH_LIMIT,
                f"Um stop agora (R$ {trade_risk}) estouraria o limite de perda do dia",
            )
        return RiskDecision.allow()

    def evaluate(self, now: datetime, snapshot: PnLSnapshot) -> RiskAction:
        """Chamar a cada tick. Diz se é preciso zerar agora."""
        self._roll_session(now)
        has_position = snapshot.position_quantity != 0

        self.lock_if_limits_hit(now, snapshot)
        if self.state.is_locked:
            return RiskAction.FLATTEN_AND_LOCK if has_position else RiskAction.NONE
        if has_position and to_b3(now).time() >= self.config.flatten_time:
            return RiskAction.FLATTEN_END_OF_DAY
        return RiskAction.NONE

    def lock_if_limits_hit(self, now: datetime, snapshot: PnLSnapshot) -> None:
        if self.state.is_locked:
            return
        if snapshot.total >= self.config.daily_target:
            self._lock(LockReason.TARGET_HIT, now)
        elif snapshot.total <= -self.config.daily_loss_limit:
            self._lock(LockReason.LOSS_LIMIT, now)

    def _lock(self, reason: LockReason, now: datetime) -> None:
        self.state.lock_reason = reason
        self.state.locked_at = now
