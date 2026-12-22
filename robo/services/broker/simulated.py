from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from robo.core.date_utils import timezone_now
from robo.core.settings import settings
from robo.domain.contracts import CONTRACTS, ContractSpec, to_money
from robo.domain.enums import Asset, OrderStatus, OrderType, Side
from robo.domain.market import Tick
from robo.domain.orders import Fill, Order, Position
from robo.services.broker.base import BrokerAdapter, BrokerError

AVERAGE_PRECISION = Decimal("0.0001")


def apply_fill(position: Position, side: Side, quantity: int, price: Decimal) -> Decimal:
    """Atualiza a posição (netting, como na B3); devolve o resultado bruto em pontos x contratos."""
    signed = side.sign * quantity
    if position.quantity == 0 or (position.quantity > 0) == (signed > 0):
        total = position.quantity + signed
        average = (position.average_price * abs(position.quantity) + price * quantity) / abs(total)
        position.average_price = average.quantize(AVERAGE_PRECISION, rounding=ROUND_HALF_UP)
        position.quantity = total
        return Decimal("0")

    closing = min(quantity, abs(position.quantity))
    points = (price - position.average_price) * (1 if position.quantity > 0 else -1)
    position.quantity += side.sign * closing
    remaining = quantity - closing
    if remaining:
        position.quantity = side.sign * remaining
        position.average_price = price
    elif position.quantity == 0:
        position.average_price = Decimal("0")
    return points * closing


class SimulatedBroker(BrokerAdapter):
    """Corretora em memória alimentada pelos ticks do mercado simulado."""

    def __init__(self, slippage_ticks: int = settings.SLIPPAGE_TICKS, limit_through_ticks: int = 0):
        """limit_through_ticks: quantos tiques o preço precisa passar do limite para executar.

        0 = encostou, executou. No backtest usamos 1, porque encostar não garante a vez na fila.
        """
        super().__init__()
        self.slippage_ticks = slippage_ticks
        self.limit_through_ticks = limit_through_ticks
        self._positions: dict[Asset, Position] = {asset: Position(asset) for asset in Asset}
        self._orders: dict[int, Order] = {}
        self._last_tick: dict[Asset, Tick] = {}
        self._next_order_id = 1

    # ---- mercado -------------------------------------------------------------

    async def on_tick(self, tick: Tick) -> None:
        """Registra o preço e executa stops e limites atingidos, na ordem em que foram criados."""
        asset = tick.asset
        self._last_tick[asset] = tick
        pending = [o for o in self._orders.values() if o.asset == asset and self._is_pending(o)]
        for order in pending:
            if not self._is_pending(order):  # um listener pode ter cancelado no meio
                continue
            fill_price = self._triggered_price(order, tick)
            if fill_price is not None:
                await self._execute(order, fill_price)

    def _triggered_price(self, order: Order, tick: Tick) -> Decimal | None:
        if order.price is None:
            return None
        price = tick.price
        spec = CONTRACTS[order.asset]
        slip = spec.tick_size * self.slippage_ticks
        if order.type is OrderType.STOP:
            # caminho contínuo: o preço passou pelo stop, executa nele; com gap, no preço do pulo
            if order.side is Side.BUY and price >= order.price:
                return (order.price if tick.continuous else max(order.price, price)) + slip
            if order.side is Side.SELL and price <= order.price:
                return (order.price if tick.continuous else min(order.price, price)) - slip
        if order.type is OrderType.LIMIT:
            through = spec.tick_size * self.limit_through_ticks
            if order.side is Side.BUY and price <= order.price - through:
                return order.price
            if order.side is Side.SELL and price >= order.price + through:
                return order.price
        return None

    # ---- consultas -------------------------------------------------------------

    async def last_price(self, asset: Asset) -> Decimal:
        return self._require_tick(asset).price

    async def get_position(self, asset: Asset) -> Position:
        return self._positions[asset]

    async def open_orders(self, asset: Asset) -> list[Order]:
        return [o for o in self._orders.values() if o.asset == asset and self._is_pending(o)]

    # ---- ordens ------------------------------------------------------------------

    async def send_market_order(
        self, asset: Asset, side: Side, quantity: int, comment: str
    ) -> Fill:
        self._validate_quantity(quantity)
        tick = self._require_tick(asset)
        slip = CONTRACTS[asset].tick_size * self.slippage_ticks * side.sign
        order = self._new_order(asset, side, OrderType.MARKET, quantity, None, comment)
        return await self._execute(order, tick.price + slip)

    async def place_stop_order(
        self, asset: Asset, side: Side, quantity: int, stop_price: Decimal, comment: str
    ) -> Order:
        return self._place_pending(asset, side, OrderType.STOP, quantity, stop_price, comment)

    async def place_limit_order(
        self, asset: Asset, side: Side, quantity: int, limit_price: Decimal, comment: str
    ) -> Order:
        order = self._place_pending(asset, side, OrderType.LIMIT, quantity, limit_price, comment)
        market = self._require_tick(asset).price
        marketable = market <= limit_price if side is Side.BUY else market >= limit_price
        if marketable:  # como na bolsa: executa na hora, ao preço de mercado
            await self._execute(order, market)
        return order

    async def modify_order(
        self, order_id: int, *, price: Decimal | None = None, quantity: int | None = None
    ) -> Order:
        order = self._require_pending(order_id)
        if price is not None:
            aligned = self._aligned(order.asset, price)
            if order.type is OrderType.STOP:
                self._ensure_stop_not_hit(order.asset, order.side, aligned)
            order.price = aligned
        if quantity is not None:
            self._validate_quantity(quantity)
            order.quantity = quantity
        return order

    async def cancel_order(self, order_id: int) -> None:
        self._require_pending(order_id).status = OrderStatus.CANCELLED

    # ---- internos ----------------------------------------------------------------

    def _place_pending(
        self,
        asset: Asset,
        side: Side,
        order_type: OrderType,
        quantity: int,
        price: Decimal,
        comment: str,
    ) -> Order:
        self._validate_quantity(quantity)
        aligned = self._aligned(asset, price)
        if order_type is OrderType.STOP:
            self._ensure_stop_not_hit(asset, side, aligned)
        return self._new_order(asset, side, order_type, quantity, aligned, comment)

    def _new_order(
        self,
        asset: Asset,
        side: Side,
        order_type: OrderType,
        quantity: int,
        price: Decimal | None,
        comment: str,
    ) -> Order:
        order = Order(
            id=self._next_order_id,
            asset=asset,
            side=side,
            type=order_type,
            quantity=quantity,
            price=price,
            comment=comment,
            created_at=self._now(asset),
        )
        self._next_order_id += 1
        self._orders[order.id] = order
        return order

    async def _execute(self, order: Order, price: Decimal) -> Fill:
        spec: ContractSpec = CONTRACTS[order.asset]
        position = self._positions[order.asset]
        points = apply_fill(position, order.side, order.quantity, price)
        realized = spec.points_to_money(points, 1)
        fee = to_money(spec.fee_per_contract * order.quantity)
        position.realized_pnl += realized
        position.fees += fee
        order.status = OrderStatus.FILLED
        fill = Fill(
            order_id=order.id,
            asset=order.asset,
            side=order.side,
            quantity=order.quantity,
            price=price,
            fee=fee,
            realized_pnl=realized,
            time=self._now(order.asset),
            comment=order.comment,
        )
        position.fills.append(fill)
        await self._notify_fill(fill)
        return fill

    def _now(self, asset: Asset) -> datetime:
        tick = self._last_tick.get(asset)
        return tick.time if tick else timezone_now()

    def _require_tick(self, asset: Asset) -> Tick:
        tick = self._last_tick.get(asset)
        if tick is None:
            raise BrokerError(f"Sem cotação de {asset} ainda")
        return tick

    def _ensure_stop_not_hit(self, asset: Asset, side: Side, stop_price: Decimal) -> None:
        market = self._require_tick(asset).price
        already_hit = market >= stop_price if side is Side.BUY else market <= stop_price
        if already_hit:
            raise BrokerError(f"Stop {stop_price} já atingido (preço atual {market})")

    def _require_pending(self, order_id: int) -> Order:
        order = self._orders.get(order_id)
        if order is None or not self._is_pending(order):
            raise BrokerError(f"Ordem {order_id} não está pendente")
        return order

    @staticmethod
    def _is_pending(order: Order) -> bool:
        return order.status is OrderStatus.PENDING

    @staticmethod
    def _validate_quantity(quantity: int) -> None:
        if quantity <= 0:
            raise BrokerError("Quantidade precisa ser positiva")

    @staticmethod
    def _aligned(asset: Asset, price: Decimal) -> Decimal:
        spec = CONTRACTS[asset]
        if spec.round_to_tick(price) != price:
            raise BrokerError(f"Preço {price} fora do tique de {asset} ({spec.tick_size})")
        return price
