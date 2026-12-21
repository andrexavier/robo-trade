from datetime import date, datetime, time
from decimal import Decimal

import pytest
from pydantic import ValidationError

from robo.core.date_utils import B3_TZ
from robo.domain.contracts import CONTRACTS
from robo.domain.enums import Asset, Side
from robo.domain.orders import Position
from robo.domain.risk import (
    LockReason,
    PnLSnapshot,
    RiskAction,
    RiskConfig,
    RiskState,
    VetoReason,
)
from robo.services.risk.manager import RiskManager, build_snapshot

SESSION = date(2026, 12, 21)
WIN = CONTRACTS[Asset.WIN]
FLAT = PnLSnapshot(realized_net=Decimal("0"), open_net=Decimal("0"), position_quantity=0)


def at(hour: int, minute: int = 0, day: date = SESSION) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=B3_TZ)


def snapshot(total: str, quantity: int = 0) -> PnLSnapshot:
    return PnLSnapshot(Decimal(total), Decimal("0"), position_quantity=quantity)


@pytest.fixture
def manager() -> RiskManager:
    return RiskManager(RiskConfig(), WIN, RiskState(session_date=SESSION), slippage_ticks=1)


def check_buy(manager: RiskManager, now: datetime, snap: PnLSnapshot, stop_points: int = 150):
    entry = Decimal("130000")
    return manager.approve_entry(now, Side.BUY, 2, entry, entry - stop_points, snap)


@pytest.mark.unit
class TestRiskConfig:
    def test_defaults_match_claude_md(self):
        config = RiskConfig()
        assert config.daily_target == Decimal("200")
        assert config.daily_loss_limit == Decimal("200")

    def test_target_and_limit_can_differ(self):
        config = RiskConfig(daily_target=Decimal("300"), daily_loss_limit=Decimal("150"))
        assert config.daily_target != config.daily_loss_limit

    @pytest.mark.parametrize("field", ["daily_target", "daily_loss_limit"])
    def test_rejects_non_positive_money(self, field: str):
        with pytest.raises(ValidationError):
            RiskConfig(**{field: Decimal("0")})

    @pytest.mark.parametrize(
        "first,last,flatten",
        [
            (time(9), time(17, 40), time(17, 40)),
            (time(17), time(17), time(17, 40)),
        ],
    )
    def test_times_must_be_in_order(self, first: time, last: time, flatten: time):
        with pytest.raises(ValidationError, match="fora de ordem"):
            RiskConfig(first_entry_time=first, last_entry_time=last, flatten_time=flatten)


@pytest.mark.unit
class TestCheckEntry:
    def test_allows_entry_within_rules(self, manager):
        # WIN, 2 contratos, stop de 150 pontos: R$ 60 + R$ 1,20 de custos + R$ 4 de
        # escorregamento (1 tique na entrada e 1 no stop) = R$ 65,20 < R$ 66,67
        assert manager.trade_risk(2, Decimal("150")) == Decimal("65.20")
        assert check_buy(manager, at(10), FLAT).allowed

    def test_approval_reserves_the_trade(self, manager):
        check_buy(manager, at(10), FLAT)
        assert manager.state.trades_count == 1

    def test_veto_does_not_count_as_trade(self, manager):
        check_buy(manager, at(17, 30), FLAT)
        assert manager.state.trades_count == 0

    @pytest.mark.parametrize("quantity", [0, -2])
    def test_vetoes_non_positive_quantity(self, manager, quantity: int):
        decision = manager.approve_entry(
            at(10), Side.BUY, quantity, Decimal("130000"), Decimal("129850"), FLAT
        )
        assert decision.reason is VetoReason.INVALID_QUANTITY

    def test_vetoes_before_first_entry_time(self, manager):
        assert check_buy(manager, at(8, 59), FLAT).reason is VetoReason.BEFORE_FIRST_ENTRY_TIME

    def test_rejects_naive_datetime(self, manager):
        with pytest.raises(ValueError, match="sem fuso"):
            check_buy(manager, datetime(2026, 12, 21, 10, 0), FLAT)

    def test_vetoes_when_position_open(self, manager):
        decision = check_buy(manager, at(10), snapshot("0", quantity=2))
        assert decision.reason is VetoReason.POSITION_OPEN

    def test_vetoes_after_last_entry_time(self, manager):
        decision = check_buy(manager, at(17, 0), FLAT)
        assert decision.reason is VetoReason.AFTER_LAST_ENTRY_TIME

    def test_vetoes_after_max_trades(self, manager):
        for _ in range(manager.config.max_trades_per_day):
            assert check_buy(manager, at(10), FLAT).allowed
        assert check_buy(manager, at(10), FLAT).reason is VetoReason.MAX_TRADES

    @pytest.mark.parametrize("side,stop", [(Side.BUY, "130050"), (Side.SELL, "129950")])
    def test_vetoes_stop_on_wrong_side(self, manager, side: Side, stop: str):
        decision = manager.approve_entry(at(10), side, 2, Decimal("130000"), Decimal(stop), FLAT)
        assert decision.reason is VetoReason.INVALID_STOP

    @pytest.mark.parametrize("stop", ["129999", "130000"])
    def test_vetoes_stop_off_tick_or_at_entry(self, manager, stop: str):
        decision = manager.approve_entry(
            at(10), Side.BUY, 2, Decimal("130000"), Decimal(stop), FLAT
        )
        assert decision.reason is VetoReason.INVALID_STOP

    def test_vetoes_stop_that_does_not_fit_three_times_in_daily_limit(self, manager):
        # 155 pontos x 2 = R$ 62 + custos e escorregamento = R$ 67,20 > R$ 66,67
        decision = check_buy(manager, at(10), FLAT, stop_points=155)
        assert decision.reason is VetoReason.STOP_TOO_WIDE

    def test_vetoes_entry_whose_stop_would_breach_daily_limit(self, manager):
        # -140 no dia; mais um stop de R$ 65,20 passaria dos R$ 200
        decision = check_buy(manager, at(10), snapshot("-140"))
        assert decision.reason is VetoReason.WOULD_BREACH_LIMIT

    def test_vetoes_entry_whose_stop_would_land_exactly_on_limit(self, manager):
        decision = check_buy(manager, at(10), snapshot("-134.80"))
        assert decision.reason is VetoReason.WOULD_BREACH_LIMIT

    def test_allows_entry_when_stop_still_fits_remaining_limit(self, manager):
        assert check_buy(manager, at(10), snapshot("-134.79")).allowed

    def test_entry_check_itself_locks_when_target_already_hit(self, manager):
        decision = check_buy(manager, at(10), snapshot("200"))
        assert decision.reason is VetoReason.LOCKED
        assert manager.state.lock_reason is LockReason.TARGET_HIT

    def test_sell_entry_measures_stop_above(self, manager):
        decision = manager.approve_entry(
            at(10), Side.SELL, 2, Decimal("130000"), Decimal("130150"), FLAT
        )
        assert decision.allowed


@pytest.mark.unit
class TestEvaluate:
    def test_does_nothing_inside_limits(self, manager):
        assert manager.evaluate(at(10), snapshot("50", quantity=2)) is RiskAction.NONE
        assert not manager.is_locked(at(10))

    def test_target_hit_with_open_position_flattens_and_locks(self, manager):
        snap = PnLSnapshot(Decimal("150"), Decimal("50"), position_quantity=1)
        assert manager.evaluate(at(11), snap) is RiskAction.FLATTEN_AND_LOCK
        assert manager.state.lock_reason is LockReason.TARGET_HIT
        assert manager.state.locked_at == at(11)

    def test_loss_limit_counts_open_result(self, manager):
        snap = PnLSnapshot(Decimal("-150"), Decimal("-50"), position_quantity=2)
        assert manager.evaluate(at(11), snap) is RiskAction.FLATTEN_AND_LOCK
        assert manager.state.lock_reason is LockReason.LOSS_LIMIT

    def test_lock_blocks_new_entries_even_after_recovery(self, manager):
        """Sem "só mais uma": travou, fica travado no dia."""
        manager.evaluate(at(11), snapshot("-200"))
        assert check_buy(manager, at(12), FLAT).reason is VetoReason.LOCKED

    def test_keeps_asking_to_flatten_while_locked_position_remains(self, manager):
        manager.evaluate(at(11), snapshot("-200", quantity=2))
        # zeragem falhou e a posição continua: pede de novo, sem trocar o motivo
        snap = PnLSnapshot(Decimal("-150"), Decimal("10"), position_quantity=2)
        assert manager.evaluate(at(11, 1), snap) is RiskAction.FLATTEN_AND_LOCK
        assert manager.state.lock_reason is LockReason.LOSS_LIMIT

    def test_locked_and_flat_needs_no_action(self, manager):
        manager.evaluate(at(11), snapshot("200"))
        assert manager.evaluate(at(11, 1), snapshot("200")) is RiskAction.NONE
        assert manager.is_locked(at(11, 1))

    def test_flattens_at_end_of_day(self, manager):
        snap = snapshot("20", quantity=1)
        assert manager.evaluate(at(17, 39), snap) is RiskAction.NONE
        assert manager.evaluate(at(17, 40), snap) is RiskAction.FLATTEN_END_OF_DAY

    def test_end_of_day_without_position_does_nothing(self, manager):
        assert manager.evaluate(at(17, 45), FLAT) is RiskAction.NONE


@pytest.mark.unit
class TestSessionRollover:
    def test_lock_is_released_on_next_session(self, manager):
        manager.evaluate(at(11), snapshot("-200"))
        assert manager.is_locked(at(16))
        assert not manager.is_locked(at(9, day=date(2026, 12, 22)))
        assert manager.state.trades_count == 0

    def test_rollover_resets_the_same_state_object(self):
        """Quem guarda a referência do estado (persistência) vê a virada."""
        state = RiskState(session_date=SESSION, trades_count=4, lock_reason=LockReason.TARGET_HIT)
        manager = RiskManager(RiskConfig(), WIN, state)
        manager.is_locked(at(9, day=date(2026, 12, 22)))
        assert manager.state is state
        assert state.session_date == date(2026, 12, 22)
        assert state.trades_count == 0
        assert state.lock_reason is None

    def test_restored_state_keeps_lock_on_same_day(self):
        """Servidor reiniciado no mesmo dia continua travado."""
        saved = RiskState(session_date=SESSION, trades_count=3, lock_reason=LockReason.LOSS_LIMIT)
        manager = RiskManager(RiskConfig(), WIN, saved)
        assert check_buy(manager, at(14), FLAT).reason is VetoReason.LOCKED

    def test_uses_b3_date_not_utc(self, manager):
        # 22h em São Paulo já é dia seguinte em UTC, mas ainda é o mesmo pregão
        manager.evaluate(at(11), snapshot("-200"))
        assert manager.is_locked(at(22))


@pytest.mark.unit
class TestBuildSnapshot:
    def test_flat_position_has_no_open_result(self):
        position = Position(Asset.WIN, realized_pnl=Decimal("30"), fees=Decimal("1.20"))
        snap = build_snapshot(position, Decimal("130000"), WIN, slippage_ticks=1)
        assert snap.realized_net == Decimal("28.80")
        assert snap.open_net == Decimal("0")

    @pytest.mark.parametrize(
        "quantity,last,expected",
        [
            # +100 pts x 2 x 0,20 = 40 - 0,60 de custo - 2,00 de escorregamento na saída
            (2, "130100", Decimal("37.40")),
            (-2, "130100", Decimal("-42.60")),
        ],
    )
    def test_open_result_discounts_exit_costs(self, quantity: int, last: str, expected: Decimal):
        position = Position(Asset.WIN, quantity=quantity, average_price=Decimal("130000"))
        snap = build_snapshot(position, Decimal(last), WIN, slippage_ticks=1)
        assert snap.open_net == expected
