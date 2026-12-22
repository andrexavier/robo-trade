"""Backtest pela linha de comando.

uv run python -m robo.cli.backtest simular --ativo WIN --dias 250
uv run python -m robo.cli.backtest otimizar --arquivo data/sim_WIN_M1.csv --ativo WIN
"""

import argparse
import time
from datetime import date
from pathlib import Path

from robo.core.date_utils import b3_now
from robo.domain.enums import Asset
from robo.services.backtest.data import simulate_history, write_mt5_csv
from robo.services.backtest.optimizer import Optimizer
from robo.services.backtest.report import write_report

DATA_DIR = Path("data")
REPORTS_DIR = Path("reports")


def _simulate(args: argparse.Namespace) -> None:
    asset = Asset(args.ativo)
    start = date.fromisoformat(args.inicio)
    print(f"Gerando {args.dias} pregões simulados de {asset}...")
    candles = simulate_history(asset, start, args.dias, seed=args.seed)
    path = DATA_DIR / f"sim_{asset}_M1.csv"
    write_mt5_csv(path, candles)
    print(f"Salvo em {path} ({len(candles)} candles de 1 minuto)")


def _optimize(args: argparse.Namespace) -> None:
    asset = Asset(args.ativo)
    path = Path(args.arquivo)
    started = time.monotonic()
    result = Optimizer(path, asset, test_fraction=args.validacao, workers=args.processos).run()
    stamp = b3_now().strftime("%Y-%m-%d_%H%M")
    report = write_report(result, path, REPORTS_DIR, stamp)
    print(f"\nPronto em {time.monotonic() - started:.0f} s. Relatório: {report}\n")
    for i, run in enumerate(result.top, 1):
        m = run.out_sample
        print(
            f"{i}. {run.settings.strategy.label} | {run.settings.exits_label} | "
            f"{run.settings.risk_label} -> validação R$ {m.net:.2f}, pior queda "
            f"R$ {m.max_drawdown:.2f}, {m.trades} operações"
        )
    if not result.top:
        print("Nenhuma configuração lucrou também no período de validação.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest do robô")
    commands = parser.add_subparsers(dest="comando", required=True)

    sim = commands.add_parser("simular", help="gera histórico simulado em data/")
    sim.add_argument("--ativo", choices=[a.value for a in Asset], default="WIN")
    sim.add_argument("--dias", type=int, default=250)
    sim.add_argument("--inicio", default="2025-01-02")
    sim.add_argument("--seed", type=int, default=1)
    sim.set_defaults(func=_simulate)

    opt = commands.add_parser("otimizar", help="testa as combinações e gera o top 5")
    opt.add_argument("--arquivo", required=True, help="CSV do MT5 ou do TradingView")
    opt.add_argument("--ativo", choices=[a.value for a in Asset], default="WIN")
    opt.add_argument("--validacao", type=float, default=1 / 3, help="fração final para validar")
    opt.add_argument("--processos", type=int, default=None)
    opt.set_defaults(func=_optimize)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
