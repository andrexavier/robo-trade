import asyncio
from collections.abc import Awaitable, Callable

from robo.domain.market import Tick
from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.market.simulated import SimulatedMarket


class SimulationRunner:
    """Entrega os ticks do mercado simulado à corretora simulada e ao motor."""

    def __init__(
        self,
        market: SimulatedMarket,
        broker: SimulatedBroker,
        engine: TradingEngine,
        on_tick: Callable[[Tick], Awaitable[None]] | None = None,
    ):
        if market.asset is not engine.asset:
            raise ValueError(f"Mercado de {market.asset} com motor de {engine.asset}")
        self.market = market
        self.broker = broker
        self.engine = engine
        self.on_tick = on_tick
        self.speed: float | None = None
        self.finished = False

    async def run(self, speed: float | None = None) -> None:
        """speed = segundos simulados por segundo real; None = sem pausa. Pode mudar rodando."""
        self.speed = speed
        for tick in self.market.ticks():
            # sem velocidade, ainda devolve a vez ao loop para a API não congelar
            await asyncio.sleep(1 / self.speed if self.speed else 0)
            async with self.engine.lock:
                await self.broker.on_tick(tick)
                await self.engine.handle_tick(tick)
            if self.on_tick is not None:
                await self.on_tick(tick)
        self.finished = True
