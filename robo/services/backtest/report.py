import csv
from dataclasses import asdict
from pathlib import Path

from robo.domain.backtest import Metrics
from robo.services.backtest.optimizer import OptimizationResult, Run


def _money(value: float) -> str:
    text = f"{abs(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-R$ {text}" if value < 0 else f"R$ {text}"


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _metrics_cells(m: Metrics) -> list[str]:
    return [
        _money(m.net),
        str(m.trades),
        _pct(m.win_rate),
        f"{_money(m.avg_win)} / {_money(m.avg_loss)}",
        _money(m.max_drawdown),
        str(m.worst_losing_streak),
        _pct(m.positive_days),
    ]


METRIC_HEADERS = [
    "Líquido",
    "Oper.",
    "Acerto",
    "Ganho médio / perda média",
    "Pior queda",
    "Pior sequência",
    "Dias positivos",
]


def _table(rows: list[list[str]], headers: list[str]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _describe(run: Run) -> str:
    s = run.settings
    return f"**{s.strategy.label}**<br>{s.exits_label}<br>{s.risk_label}"


def write_report(result: OptimizationResult, data_path: Path, out_dir: Path, stamp: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    asset = result.asset
    report = out_dir / f"backtest_{asset}_{stamp}.md"
    simulated = "sim" in data_path.name.lower()

    lines = [
        f"# Backtest {asset} — {stamp}",
        "",
        f"- Dados: `{data_path.name}`" + (" (**simulados**)" if simulated else ""),
        f"- Escolha (dentro da amostra): {result.in_sample_days[0]} a {result.in_sample_days[1]}",
        f"- Validação (fora da amostra, nunca usada para escolher): "
        f"{result.out_sample_days[0]} a {result.out_sample_days[1]}",
        f"- Combinações testadas: {result.total_runs}",
        "- Custos incluídos: taxas por contrato, 1 tique de escorregamento em entradas e stops, "
        "alvo só executa se o preço passar 1 tique dele.",
        "",
    ]
    if simulated:
        lines += [
            "> **Atenção:** dados simulados. O simulador tem fases de tendência, então estratégias "
            "de tendência tendem a ir bem aqui. Isso testa a ferramenta, não o mercado real.",
            "",
        ]

    lines += ["## Top 5 (validadas fora da amostra)", ""]
    if result.top:
        rows = [
            [str(i), _describe(r), *_metrics_cells(r.out_sample), _money(r.in_sample.net)]
            for i, r in enumerate(result.top, 1)
        ]
        lines += _table(rows, ["#", "Configuração", *METRIC_HEADERS, "Líquido na escolha"])
    else:
        lines += ["Nenhuma configuração lucrou também no período de validação."]

    b = result.baseline
    lines += [
        "",
        "## Configuração atual do robô (para comparar)",
        "",
        *_table(
            [[_describe(b), *_metrics_cells(b.out_sample), _money(b.in_sample.net)]],
            ["Configuração", *METRIC_HEADERS, "Líquido na escolha"],
        ),
        "",
        "## Finalistas do período de escolha",
        "",
        f"As {len(result.finalists)} melhores no período de escolha e como foram na validação. "
        "Muitas caírem na validação é sinal de que o resultado da escolha foi sorte.",
        "",
        *_table(
            [
                [
                    _describe(r),
                    _money(r.in_sample.net),
                    _money(r.in_sample.max_drawdown),
                    _money(r.out_sample.net),
                    _money(r.out_sample.max_drawdown),
                ]
                for r in result.finalists
            ],
            [
                "Configuração",
                "Líquido escolha",
                "Pior queda escolha",
                "Líquido validação",
                "Pior queda validação",
            ],
        ),
        "",
        "## Como ler",
        "",
        "- **Líquido:** resultado em R$ já descontando taxas e escorregamento.",
        "- **Acerto:** % de operações com lucro. Sozinho não diz nada; olhe junto com ganho médio "
        "e perda média.",
        "- **Pior queda:** maior distância entre um pico do saldo acumulado e o fundo seguinte.",
        "- **Pior sequência:** operações perdedoras seguidas.",
        "- O ranking usa líquido ÷ pior queda (quanto ganhou para cada R$ 1 de queda), com no "
        "mínimo 30 operações.",
    ]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _write_runs_csv(result, out_dir / f"backtest_{asset}_{stamp}.csv")
    return report


def _write_runs_csv(result: OptimizationResult, path: Path) -> None:
    fields = list(asdict(result.all_runs[0].in_sample).keys()) if result.all_runs else []
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["estrategia", "saidas", "risco", *fields])
        for run in result.all_runs:
            s = run.settings
            writer.writerow(
                [s.strategy.label, s.exits_label, s.risk_label, *asdict(run.in_sample).values()]
            )
