from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from robo.core.date_utils import B3_TZ
from robo.domain.contracts import CONTRACTS
from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset, OrderType, Side
from robo.domain.market import Tick
from robo.domain.risk import RiskConfig, RiskState
from robo.domain.strategy import Signal
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.risk.manager import RiskManager
from tests.unit.test_engine import SESSION, ScriptedStrategy


class ExitHarness:
    def __init__(self, config: EngineConfig):
        self.broker = SimulatedBroker(slippage_ticks=1)
        self.strategy = ScriptedStrategy()
        risk = RiskManager(
            RiskConfig(), CONTRACTS[Asset.WIN], RiskState(session_date=SESSION), slippage_ticks=1
        )
        self.engine = TradingEngine(config, self.broker, risk, self.strategy)
        self.now = datetime.combine(SESSION, time(10, 0), tzinfo=B3_TZ)

    async def tick(self, price: str, at: datetime | None = None) -> None:
        self.now = at or self.now + timedelta(seconds=1)
        tick = Tick(Asset.WIN, self.now, Decimal(price), 1)
        await self.broker.on_tick(tick)
        await self.engine.handle_tick(tick)

    async def buy(self) -> None:
        """Entra comprado a 130005 (130000 + escorregamento)."""
        await self.tick("130000")
        await self.engine.start()
        self.strategy.next_signal = Signal(Side.BUY, "teste")
        await self.tick("130000", at=self.now.replace(minute=5, second=0))

    async def stop_price(self) -> Decimal | None:
        stops = [o for o in await self.broker.open_orders(Asset.WIN) if o.type is OrderType.STOP]
        return stops[0].price if stops else None

    async def position(self) -> int:
        return (await self.broker.get_position(Asset.WIN)).quantity


@pytest.mark.unit
class TestExitConfig:
    def test_final_target_must_be_beyond_partial(self):
        with pytest.raises(ValidationError, match="alvo final"):
            EngineConfig(target_points=Decimal("150"), final_target_points=Decimal("150"))

    def test_trailing_must_be_multiple_of_tick(self):
        with pytest.raises(ValidationError, match="múltiplo do tique"):
            EngineConfig(trailing_points=Decimal("102"))


@pytest.mark.unit
class TestFinalTarget:
    async def test_remainder_exits_at_final_target(self):
        h = ExitHarness(EngineConfig(final_target_points=Decimal("300")))
        await h.buy()
        limits = [o for o in await h.broker.open_orders(Asset.WIN) if o.type is OrderType.LIMIT]
        assert sorted(o.price for o in limits) == [Decimal("130155"), Decimal("130305")]

        await h.tick("130160")  # parcial
        assert await h.position() == 1
        await h.tick("130310")  # alvo final
        assert await h.position() == 0
        assert await h.broker.open_orders(Asset.WIN) == []
        trade = h.engine.trades[0]
        assert trade.exit_price == Decimal("130305")
        # 150 + 300 pontos x R$ 0,20 - 4 lados x R$ 0,30
        assert trade.result_net == Decimal("88.80")

    async def test_single_target_for_all_without_partial(self):
        h = ExitHarness(EngineConfig(partial_quantity=0, final_target_points=Decimal("200")))
        await h.buy()
        await h.tick("130210")
        assert await h.position() == 0
        assert h.engine.trades[0].exit_price == Decimal("130205")


@pytest.mark.unit
class TestTrailingStop:
    async def test_follows_price_after_partial_and_never_moves_back(self):
        h = ExitHarness(EngineConfig(trailing_points=Decimal("100")))
        await h.buy()
        await h.tick("130160")  # parcial; stop vai para a entrada e já segue o preço
        assert await h.stop_price() == Decimal("130060")
        await h.tick("130300")
        assert await h.stop_price() == Decimal("130200")
        await h.tick("130250")  # recuo não mexe no stop
        assert await h.stop_price() == Decimal("130200")

        await h.tick("130195")
        assert await h.position() == 0
        assert h.engine.trades[0].exit_price == Decimal(
            "130190"
        )  # pulo até 130195 - escorregamento

    async def test_without_partial_starts_only_when_entry_is_protected(self):
        h = ExitHarness(EngineConfig(partial_quantity=0, trailing_points=Decimal("100")))
        await h.buy()
        await h.tick("130050")
        assert await h.stop_price() == Decimal("129855")  # ainda não garante a entrada
        await h.tick("130105")
        assert await h.stop_price() == Decimal("130005")
        await h.tick("130155")
        assert await h.stop_price() == Decimal("130055")
