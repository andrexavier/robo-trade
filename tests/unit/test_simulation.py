from datetime import date
from decimal import Decimal

import pytest

from robo.domain.contracts import CONTRACTS
from robo.domain.engine import EngineConfig, EngineState
from robo.domain.enums import Asset
from robo.domain.risk import RiskConfig, RiskState
from robo.domain.strategy import MovingAverageCrossConfig
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.market.simulated import SimulatedMarket
from robo.services.risk.manager import RiskManager
from robo.services.simulation import SimulationRunner
from robo.services.strategy.ma_cross import MovingAverageCrossStrategy

SESSION = date(2026, 12, 21)


async def run_day(asset: Asset, seed: int) -> tuple[TradingEngine, SimulatedBroker]:
    broker = SimulatedBroker(slippage_ticks=1)
    risk = RiskManager(RiskConfig(), CONTRACTS[asset], RiskState(SESSION), slippage_ticks=1)
    strategy = MovingAverageCrossStrategy(MovingAverageCrossConfig())
    engine = TradingEngine(EngineConfig(asset=asset), broker, risk, strategy)
    await engine.start()
    await SimulationRunner(SimulatedMarket(asset, SESSION, seed=seed), broker, engine).run()
    return engine, broker


@pytest.mark.unit
class TestFullSimulatedSession:
    """Pregão inteiro com a estratégia de verdade: as regras de segurança valem sempre."""

    @pytest.mark.parametrize("asset", list(Asset))
    @pytest.mark.parametrize("seed", range(1, 9))
    async def test_session_invariants(self, asset: Asset, seed: int):
        engine, broker = await run_day(asset, seed)
        position = await broker.get_position(asset)

        assert position.is_flat, "termina o dia zerado"
        assert await broker.open_orders(asset) == [], "sem ordem pendurada"
        assert len(engine.trades) <= RiskConfig().max_trades_per_day
        assert all(not t.is_open for t in engine.trades)
        assert all(abs(f.quantity) <= 2 for f in position.fills)

        result = position.realized_net
        limit = RiskConfig().daily_loss_limit
        if engine.state is not EngineState.LOCKED:
            assert -limit < result < RiskConfig().daily_target
        # a trava age no tick em que o limite é atingido: estoura só pelo escorregamento
        assert result > -limit - Decimal("30")

    def test_runner_rejects_market_of_other_asset(self):
        broker = SimulatedBroker()
        risk = RiskManager(RiskConfig(), CONTRACTS[Asset.WIN], RiskState(SESSION))
        strategy = MovingAverageCrossStrategy(MovingAverageCrossConfig())
        engine = TradingEngine(EngineConfig(asset=Asset.WIN), broker, risk, strategy)
        with pytest.raises(ValueError, match="Mercado de WDO"):
            SimulationRunner(SimulatedMarket(Asset.WDO, SESSION), broker, engine)

    async def test_trades_happen_on_a_normal_day(self):
        engine, _ = await run_day(Asset.WIN, seed=1)
        assert engine.trades, "a estratégia precisa operar no simulado"
