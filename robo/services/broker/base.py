from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from decimal import Decimal

from robo.core.logging import log_error
from robo.domain.enums import Asset, Side
from robo.domain.orders import Fill, Order, Position

FillListener = Callable[[Fill], Awaitable[None]]


class BrokerError(Exception):
    """Ordem recusada pela corretora (simulada ou real)."""


class BrokerAdapter(ABC):
    """Tudo que o robô precisa da corretora. Implementações: simulada (Mac) e MT5 (Windows)."""

    def __init__(self) -> None:
        self._fill_listeners: list[FillListener] = []

    def add_fill_listener(self, listener: FillListener) -> None:
        self._fill_listeners.append(listener)

    async def _notify_fill(self, fill: Fill) -> None:
        """Um ouvinte com erro não pode impedir os outros nem o resto do processamento."""
        for listener in self._fill_listeners:
            try:
                await listener(fill)
            except Exception as e:
                log_error(f"Fill listener failed for order {fill.order_id}: {e}")

    @abstractmethod
    async def last_price(self, asset: Asset) -> Decimal: ...

    @abstractmethod
    async def get_position(self, asset: Asset) -> Position: ...

    @abstractmethod
    async def open_orders(self, asset: Asset) -> list[Order]: ...

    @abstractmethod
    async def send_market_order(
        self, asset: Asset, side: Side, quantity: int, comment: str
    ) -> Fill: ...

    @abstractmethod
    async def place_stop_order(
        self, asset: Asset, side: Side, quantity: int, stop_price: Decimal, comment: str
    ) -> Order: ...

    @abstractmethod
    async def place_limit_order(
        self, asset: Asset, side: Side, quantity: int, limit_price: Decimal, comment: str
    ) -> Order: ...

    @abstractmethod
    async def modify_order(
        self, order_id: int, *, price: Decimal | None = None, quantity: int | None = None
    ) -> Order: ...

    @abstractmethod
    async def cancel_order(self, order_id: int) -> None: ...

    async def cancel_all(self, asset: Asset) -> None:
        for order in await self.open_orders(asset):
            await self.cancel_order(order.id)

    async def flatten(self, asset: Asset, comment: str = "Zerar") -> Fill | None:
        """Fecha a posição a mercado e só então cancela as pendentes.

        Nessa ordem, se o fechamento falhar, o stop continua protegendo a posição.
        """
        position = await self.get_position(asset)
        fill = None
        if not position.is_flat and position.side is not None:
            fill = await self.send_market_order(
                asset, position.side.opposite, abs(position.quantity), comment
            )
        await self.cancel_all(asset)
        return fill
