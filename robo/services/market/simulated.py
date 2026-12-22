import asyncio
import random
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from robo.core.date_utils import B3_TZ
from robo.domain.contracts import CONTRACTS
from robo.domain.enums import Asset
from robo.domain.market import Tick


@dataclass(frozen=True)
class SimulationProfile:
    start_price: Decimal
    volatility_ticks: float  # desvio padrão do passo por segundo, em tiques
    trend_ticks: float  # deriva por segundo, em tiques, nas fases de tendência


PROFILES: dict[Asset, SimulationProfile] = {
    Asset.WIN: SimulationProfile(Decimal("130000"), volatility_ticks=0.9, trend_ticks=0.03),
    Asset.WDO: SimulationProfile(Decimal("5500"), volatility_ticks=0.4, trend_ticks=0.008),
}


class SimulatedMarket:
    """Passeio aleatório com fases de tendência e lateralidade, um tick por segundo.

    Com a mesma seed gera sempre o mesmo pregão, o que deixa os testes reproduzíveis.
    """

    def __init__(
        self,
        asset: Asset,
        session_date: date,
        seed: int | None = None,
        open_time: time = time(9, 0),
        close_time: time = time(18, 0),
        regime_minutes: tuple[int, int] = (20, 60),
        start_price: Decimal | None = None,
    ):
        self.asset = asset
        self.spec = CONTRACTS[asset]
        self.profile = PROFILES[asset]
        self.start = datetime.combine(session_date, open_time, tzinfo=B3_TZ)
        self.end = datetime.combine(session_date, close_time, tzinfo=B3_TZ)
        self.regime_minutes = regime_minutes
        self.start_price = start_price or self.profile.start_price
        self._random = random.Random(seed)

    def ticks(self) -> Iterator[Tick]:
        price = self.start_price
        current = self.start
        drift = 0.0
        regime_end = current
        while current < self.end:
            if current >= regime_end:
                drift = self._random.choice((-1, 0, 1)) * self.profile.trend_ticks
                regime_end = current + timedelta(minutes=self._random.randint(*self.regime_minutes))
            step = round(self._random.gauss(drift, self.profile.volatility_ticks))
            price = price + step * self.spec.tick_size
            volume = self._random.randint(1, 20)
            yield Tick(asset=self.asset, time=current, price=price, volume=volume)
            current += timedelta(seconds=1)

    async def stream(self, speed: float | None = None) -> AsyncIterator[Tick]:
        """Entrega os ticks no ritmo do relógio multiplicado por speed; None = sem pausa."""
        for tick in self.ticks():
            if speed:
                await asyncio.sleep(1 / speed)
            yield tick
