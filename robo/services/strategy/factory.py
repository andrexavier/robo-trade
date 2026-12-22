from robo.domain.strategy import (
    BollingerConfig,
    DonchianConfig,
    MovingAverageCrossConfig,
    OpeningRangeConfig,
    PullbackConfig,
    RsiConfig,
    StrategyConfig,
    StrategySpec,
    VwapPullbackConfig,
)
from robo.services.strategy.base import Strategy
from robo.services.strategy.bollinger import BollingerStrategy
from robo.services.strategy.donchian import DonchianStrategy
from robo.services.strategy.filters import FilteredStrategy
from robo.services.strategy.ma_cross import MovingAverageCrossStrategy
from robo.services.strategy.opening_range import OpeningRangeStrategy
from robo.services.strategy.pullback import PullbackStrategy
from robo.services.strategy.rsi import RsiStrategy
from robo.services.strategy.vwap_pullback import VwapPullbackStrategy


def _build_base(config: StrategyConfig) -> Strategy:
    match config:
        case MovingAverageCrossConfig():
            return MovingAverageCrossStrategy(config)
        case OpeningRangeConfig():
            return OpeningRangeStrategy(config)
        case PullbackConfig():
            return PullbackStrategy(config)
        case VwapPullbackConfig():
            return VwapPullbackStrategy(config)
        case BollingerConfig():
            return BollingerStrategy(config)
        case RsiConfig():
            return RsiStrategy(config)
        case DonchianConfig():
            return DonchianStrategy(config)
    raise ValueError(f"Estratégia desconhecida: {config}")


def build_strategy(spec: StrategySpec) -> Strategy:
    base = _build_base(spec.strategy)
    filters = spec.filters
    if filters.trend_period or filters.vwap_side or filters.skip_windows:
        return FilteredStrategy(base, filters)
    return base
