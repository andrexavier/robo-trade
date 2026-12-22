from decimal import Decimal
from itertools import product

from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset
from robo.domain.risk import RiskConfig
from robo.domain.strategy import (
    AVOID_OPEN_AND_LUNCH,
    BollingerConfig,
    DonchianConfig,
    FilterConfig,
    MovingAverageCrossConfig,
    MovingAverageType,
    OpeningRangeConfig,
    PullbackConfig,
    RsiConfig,
    StrategyConfig,
    StrategySpec,
    VwapPullbackConfig,
)


def _d(value: str) -> Decimal:
    return Decimal(value)


def base_strategies() -> list[StrategyConfig]:
    strategies: list[StrategyConfig] = []
    for (fast, slow), average in product(
        ((5, 20), (9, 21), (20, 50)), (MovingAverageType.EMA, MovingAverageType.SMA)
    ):
        strategies.append(
            MovingAverageCrossConfig(fast_period=fast, slow_period=slow, average_type=average)
        )
    strategies += [OpeningRangeConfig(minutes=m) for m in (15, 30, 60)]
    strategies += [PullbackConfig(fast_period=f, slow_period=s) for f, s in ((9, 21), (20, 50))]
    strategies += [VwapPullbackConfig(confirm=c) for c in (3, 6)]
    strategies += [BollingerConfig(period=20, width=_d(w)) for w in ("2", "2.5")]
    strategies += [
        RsiConfig(period=p, oversold=_d(lo), overbought=_d(hi))
        for p, lo, hi in ((14, "30", "70"), (14, "20", "80"), (7, "30", "70"))
    ]
    strategies += [DonchianConfig(period=p) for p in (12, 24, 48)]
    return strategies


def filter_variants() -> list[FilterConfig]:
    windows = list(AVOID_OPEN_AND_LUNCH)
    return [
        FilterConfig(),
        FilterConfig(trend_period=200),
        FilterConfig(vwap_side=True),
        FilterConfig(skip_windows=windows),
        FilterConfig(trend_period=200, skip_windows=windows),
    ]


def strategy_specs() -> list[StrategySpec]:
    combos = product(base_strategies(), filter_variants())
    return [StrategySpec(strategy=s, filters=f) for s, f in combos]


def default_exit(asset: Asset) -> EngineConfig:
    if asset is Asset.WDO:  # 2 contratos com limite de R$ 200 só cabem stop de 2 pontos
        return EngineConfig(
            asset=asset,
            quantity=1,
            partial_quantity=0,
            stop_points=_d("4"),
            final_target_points=_d("5"),
        )
    return EngineConfig(asset=asset)


def exit_variants(asset: Asset) -> list[EngineConfig]:
    """Combinações de stop, parcial, alvo final e stop móvel que cabem no limite padrão."""
    configs: list[EngineConfig] = []
    if asset is Asset.WIN:
        for stop, target in product(("100", "150"), ("100", "150", "250")):
            t = _d(target)
            common = dict(asset=asset, quantity=2, partial_quantity=1, stop_points=_d(stop))
            configs += [
                EngineConfig(**common, target_points=t),
                EngineConfig(**common, target_points=t, final_target_points=t * 2),
                EngineConfig(**common, target_points=t, trailing_points=_d("100")),
                EngineConfig(**common, target_points=t, trailing_points=_d("200")),
            ]
        for stop in ("150", "250", "300"):
            common = dict(asset=asset, quantity=1, partial_quantity=0, stop_points=_d(stop))
            targets = ("150", "300", "450")
            configs += [EngineConfig(**common, final_target_points=_d(t)) for t in targets]
            configs.append(EngineConfig(**common, trailing_points=_d("150")))
    else:
        for stop in ("3", "4", "5"):
            common = dict(asset=asset, quantity=1, partial_quantity=0, stop_points=_d(stop))
            configs += [EngineConfig(**common, final_target_points=_d(t)) for t in ("3", "5", "8")]
            configs += [EngineConfig(**common, trailing_points=_d(t)) for t in ("2", "3")]
        for target in ("2", "3"):
            common = dict(
                asset=asset,
                quantity=2,
                partial_quantity=1,
                stop_points=_d("2"),
                target_points=_d(target),
            )
            configs += [EngineConfig(**common), EngineConfig(**common, trailing_points=_d("2"))]
    return configs


def risk_variants() -> list[RiskConfig]:
    return [
        RiskConfig(daily_target=_d(target), daily_loss_limit=_d(limit))
        for target, limit in product(("150", "200", "300", "500"), ("150", "200", "300"))
    ]
