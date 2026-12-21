from robo.services.broker.simulated import SimulatedBroker
from robo.services.engine import TradingEngine
from robo.services.market.simulated import SimulatedMarket


class SimulationRunner:
    """Entrega os ticks do mercado simulado à corretora simulada e ao motor."""

    def __init__(self, market: SimulatedMarket, broker: SimulatedBroker, engine: TradingEngine):
        if market.asset is not engine.asset:
            raise ValueError(f"Mercado de {market.asset} com motor de {engine.asset}")
        self.market = market
        self.broker = broker
        self.engine = engine

    async def run(self, speed: float | None = None) -> None:
        async for tick in self.market.stream(speed):
            async with self.engine.lock:
                await self.broker.on_tick(tick)
                await self.engine.handle_tick(tick)
