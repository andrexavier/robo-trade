from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from robo.core.settings import settings
from robo.domain.enums import Asset

CENTS = Decimal("0.01")


def to_money(value: Decimal) -> Decimal:
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ContractSpec:
    asset: Asset
    point_value: Decimal  # R$ por ponto, por contrato
    tick_size: Decimal  # menor variação de preço, em pontos
    fee_per_contract: Decimal  # R$ por contrato, por lado

    @property
    def tick_value(self) -> Decimal:
        return self.point_value * self.tick_size

    def round_to_tick(self, price: Decimal) -> Decimal:
        ticks = (price / self.tick_size).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        return ticks * self.tick_size

    def points_to_money(self, points: Decimal, quantity: int) -> Decimal:
        return to_money(points * self.point_value * quantity)


CONTRACTS: dict[Asset, ContractSpec] = {
    Asset.WIN: ContractSpec(
        asset=Asset.WIN,
        point_value=Decimal("0.20"),
        tick_size=Decimal("5"),
        fee_per_contract=settings.FEE_PER_CONTRACT_WIN,
    ),
    Asset.WDO: ContractSpec(
        asset=Asset.WDO,
        point_value=Decimal("10.00"),
        tick_size=Decimal("0.5"),
        fee_per_contract=settings.FEE_PER_CONTRACT_WDO,
    ),
}
