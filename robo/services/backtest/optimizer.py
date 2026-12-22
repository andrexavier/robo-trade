import asyncio
import math
import os
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from robo.domain.backtest import BacktestSettings, Metrics
from robo.domain.engine import EngineConfig
from robo.domain.enums import Asset
from robo.domain.risk import RiskConfig
from robo.domain.strategy import StrategyKind, StrategySpec
from robo.services.backtest import grid
from robo.services.backtest.data import group_by_session, load_candles
from robo.services.backtest.metrics import compute_metrics
from robo.services.backtest.runner import Session, run_backtest

STAGE1_KEEP = 15
STAGE2_KEEP = 10
STAGE3_KEEP = 20
TOP = 5
MIN_TRADES_PER_DAY = 0.25  # menos que isso é amostra pequena demais para confiar

_sessions: dict[str, list[Session]] = {}


@dataclass(frozen=True)
class Run:
    settings: BacktestSettings
    in_sample: Metrics
    out_sample: Metrics | None = None

    @property
    def score(self) -> float:
        return score(self.in_sample)


@dataclass(frozen=True)
class OptimizationResult:
    asset: Asset
    in_sample_days: tuple[str, str]
    out_sample_days: tuple[str, str]
    total_runs: int
    baseline: Run
    finalists: list[Run]  # as melhores no período de escolha, já com o resultado fora dele
    top: list[Run]  # até TOP, uma por estratégia, que continuaram boas fora da amostra
    all_runs: list[Run]


def score(metrics: Metrics) -> float:
    """Quanto ganhou para cada R$ 1 da pior queda; amostra pequena não entra no ranking."""
    if metrics.trades < max(30, metrics.days * MIN_TRADES_PER_DAY):
        return -math.inf
    if metrics.max_drawdown == 0:
        return metrics.net
    return metrics.net / metrics.max_drawdown


def split_sessions(
    sessions: Sequence[Session], test_fraction: float
) -> tuple[list[Session], list[Session]]:
    cut = round(len(sessions) * (1 - test_fraction))
    if cut < 1 or cut >= len(sessions):
        raise ValueError("Poucos pregões para separar escolha e validação")
    return list(sessions[:cut]), list(sessions[cut:])


def _load(path: str, test_fraction: float) -> None:
    sessions = group_by_session(load_candles(Path(path)))
    _sessions["in"], _sessions["out"] = split_sessions(sessions, test_fraction)


def _evaluate(task: tuple[BacktestSettings, str]) -> Metrics:
    settings, period = task
    return compute_metrics(asyncio.run(run_backtest(_sessions[period], settings)))


class Optimizer:
    def __init__(
        self,
        data_path: Path,
        asset: Asset,
        test_fraction: float = 1 / 3,
        workers: int | None = None,
        progress: Callable[[str], None] = print,
    ):
        self.data_path = data_path
        self.asset = asset
        self.test_fraction = test_fraction
        # metade dos núcleos: deixa o computador usável enquanto roda
        self.workers = workers or max(1, (os.cpu_count() or 2) // 2)
        self.progress = progress
        self._runs: list[Run] = []

    def run(self) -> OptimizationResult:
        _load(str(self.data_path), self.test_fraction)
        in_days, out_days = _sessions["in"], _sessions["out"]
        with ProcessPoolExecutor(
            self.workers, initializer=_load, initargs=(str(self.data_path), self.test_fraction)
        ) as pool:
            self._pool = pool
            stage1 = self._stage(
                "1/3 estratégias e filtros",
                [self._settings(spec=s) for s in grid.strategy_specs()],
            )
            best_specs = [r.settings.strategy for r in _best(stage1, STAGE1_KEEP)]
            stage2 = self._stage(
                "2/3 saídas (stop, alvo, parcial, stop móvel)",
                [
                    self._settings(spec=s, engine=e)
                    for s in best_specs
                    for e in grid.exit_variants(self.asset)
                ],
            )
            best_pairs = [
                (r.settings.strategy, r.settings.engine) for r in _best(stage2, STAGE2_KEEP)
            ]
            stage3 = self._stage(
                "3/3 meta e limite do dia",
                [
                    self._settings(spec=s, engine=e, risk=r)
                    for s, e in best_pairs
                    for r in grid.risk_variants()
                ],
            )
            # a melhor configuração de cada estratégia, para o top 5 não virar 5 variações da mesma,
            # mais a melhor de cada família, para toda família ter chance na validação
            every_run = stage1 + stage2 + stage3
            pool_of_finalists = _best(every_run, STAGE3_KEEP, one_per_strategy=True)
            for family in StrategyKind:
                family_runs = [r for r in every_run if r.settings.strategy.strategy.kind is family]
                best = _best(family_runs, 1)
                if best and best[0] not in pool_of_finalists:
                    pool_of_finalists.append(best[0])
            # configuração que o robô usa hoje, para comparar
            baseline_settings = BacktestSettings(
                asset=self.asset, engine=EngineConfig(asset=self.asset)
            )
            self.progress("Validando fora da amostra...")
            out = list(
                pool.map(
                    _evaluate,
                    [(r.settings, "out") for r in pool_of_finalists] + [(baseline_settings, "out")],
                )
            )
            baseline_in = next((r for r in stage1 if r.settings == baseline_settings), None) or Run(
                baseline_settings, _evaluate((baseline_settings, "in"))
            )

        out_finalists, out_baseline = out[:-1], out[-1]
        finalists = [
            Run(r.settings, r.in_sample, metrics)
            for r, metrics in zip(pool_of_finalists, out_finalists, strict=True)
        ]
        baseline = Run(baseline_in.settings, baseline_in.in_sample, out_baseline)
        return OptimizationResult(
            asset=self.asset,
            in_sample_days=(str(in_days[0][0]), str(in_days[-1][0])),
            out_sample_days=(str(out_days[0][0]), str(out_days[-1][0])),
            total_runs=len(self._runs) + len(out),
            baseline=baseline,
            finalists=finalists,
            top=pick_top(finalists),
            all_runs=self._runs,
        )

    def _settings(
        self,
        spec: StrategySpec | None = None,
        engine: EngineConfig | None = None,
        risk: RiskConfig | None = None,
    ) -> BacktestSettings:
        values: dict = {"asset": self.asset, "engine": engine or grid.default_exit(self.asset)}
        if spec is not None:
            values["strategy"] = spec
        if risk is not None:
            values["risk"] = risk
        return BacktestSettings(**values)

    def _stage(self, name: str, settings: list[BacktestSettings]) -> list[Run]:
        self.progress(f"Etapa {name}: {len(settings)} combinações...")
        metrics = self._pool.map(_evaluate, [(s, "in") for s in settings], chunksize=4)
        runs = [Run(s, m) for s, m in zip(settings, metrics, strict=True)]
        self._runs.extend(runs)
        return runs


def _best(runs: list[Run], keep: int, one_per_strategy: bool = False) -> list[Run]:
    seen: set[str] = set()
    ranked: list[Run] = []
    for run in sorted(runs, key=lambda r: r.score, reverse=True):
        key = run.settings.strategy.label if one_per_strategy else run.settings.model_dump_json()
        if run.score == -math.inf or key in seen:
            continue
        seen.add(key)
        ranked.append(run)
        if len(ranked) == keep:
            break
    return ranked


def pick_top(finalists: list[Run]) -> list[Run]:
    """Só entra quem lucrou fora da amostra, com operações suficientes; uma por família."""
    top: list[Run] = []
    families: set[StrategyKind] = set()
    survivors = [
        r
        for r in finalists
        if r.out_sample and r.out_sample.net > 0 and score(r.out_sample) != -math.inf
    ]
    for run in sorted(survivors, key=lambda r: score(r.out_sample), reverse=True):
        family = run.settings.strategy.strategy.kind
        if family in families:
            continue
        families.add(family)
        top.append(run)
        if len(top) == TOP:
            break
    return top
