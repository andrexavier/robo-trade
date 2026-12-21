from decimal import Decimal

import pytest

from robo.domain.contracts import CONTRACTS
from robo.domain.enums import Asset


@pytest.mark.unit
class TestContractSpec:
    @pytest.mark.parametrize(
        "asset,tick_value",
        [(Asset.WIN, Decimal("1.00")), (Asset.WDO, Decimal("5.00"))],
    )
    def test_tick_value(self, asset: Asset, tick_value: Decimal):
        assert CONTRACTS[asset].tick_value == tick_value

    def test_win_stop_example_from_claude_md(self):
        # WIN, 2 contratos, stop de 150 pontos = R$ 60
        assert CONTRACTS[Asset.WIN].points_to_money(Decimal("150"), 2) == Decimal("60")

    @pytest.mark.parametrize(
        "asset,raw,expected",
        [
            (Asset.WIN, Decimal("130002"), Decimal("130000")),
            (Asset.WIN, Decimal("130003"), Decimal("130005")),
            (Asset.WDO, Decimal("5500.2"), Decimal("5500.0")),
            (Asset.WDO, Decimal("5500.3"), Decimal("5500.5")),
        ],
    )
    def test_round_to_tick(self, asset: Asset, raw: Decimal, expected: Decimal):
        assert CONTRACTS[asset].round_to_tick(raw) == expected
