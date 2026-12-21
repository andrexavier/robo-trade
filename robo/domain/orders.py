from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from robo.domain.enums import Asset, OrderStatus, OrderType, Side


@dataclass
class Order:
    id: int
    asset: Asset
    side: Side
    type: OrderType
    quantity: int
    price: Decimal | None  # gatilho do stop ou preço do limite; None a mercado
    comment: str
    created_at: datetime
    status: OrderStatus = OrderStatus.PENDING


@dataclass(frozen=True)
class Fill:
    order_id: int
    asset: Asset
    side: Side
    quantity: int
    price: Decimal
    fee: Decimal
    realized_pnl: Decimal  # resultado bruto do que esta execução fechou
    time: datetime
    comment: str


@dataclass
class Position:
    asset: Asset
    quantity: int = 0  # positivo comprado, negativo vendido
    average_price: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")  # bruto, do dia
    fees: Decimal = Decimal("0")  # custos pagos no dia
    fills: list[Fill] = field(default_factory=list)

    @property
    def is_flat(self) -> bool:
        return self.quantity == 0

    @property
    def side(self) -> Side | None:
        if self.quantity == 0:
            return None
        return Side.BUY if self.quantity > 0 else Side.SELL

    @property
    def realized_net(self) -> Decimal:
        return self.realized_pnl - self.fees
