"""P4 — results tables and charts for the deck. Owner: P4.

    python -m fts.evaluation.report --period train --n-variants 12

Loads trades_log (and shocks, for the within-A5 coherence contrast) through fts.io,
splits to the period (test and holdout stay sealed until gate G3), and writes to
data/out/<source>/results_<period>/:
    summary.csv         one row per strategy (stats.summarize)
    hypotheses.csv      the H1-H4 table
    costs.csv           net P&L at 1x/2x/3x cost and break-even multiple
    results.md          the three tables as Markdown, for the deck notes
    strategies.png      mean net P&L per trade with 95% event-clustered CIs
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .. import io  # noqa: E402
from . import stats  # noqa: E402
from .hypotheses import cost_sensitivity, hypothesis_table  # noqa: E402

STRATEGY_ORDER = ["A", "A5", "B", "C", "D", "E", "F", "E_hedged"]
LABELS = {"A": "A  immediate", "A5": "A5 immediate +5 min", "B": "B  fixed 30-min delay",
          "C": "C  exhaustion", "D": "D  liquidity + exhaustion", "E": "E  coherence filter",
          "F": "F  coherence + exhaustion", "E_hedged": "E hedged"}
COHERENCE = {"E", "F", "E_hedged"}


def _md(df: pd.DataFrame) -> str:
    """Markdown table without the optional tabulate dependency."""
    head = "| " + " | ".join(map(str, df.columns)) + " |"
    rule = "| " + " | ".join("---" for _ in df.columns) + " |"
    body = ["| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |"
            for row in df.itertuples(index=False)]
    return "\n".join([head, rule, *body])


def plot_strategies(summary: pd.DataFrame, path: Path, title: str, note: str) -> Path:
    order = [s for s in STRATEGY_ORDER if s in summary.index][::-1]
    s = summary.loc[order]
    fig, ax = plt.subplots(figsize=(8, 0.55 * len(order) + 1.6))
    y = range(len(order))
    colors = ["#2a6fdb" if k in COHERENCE else "#8a8a8a" for k in order]
    ax.hlines(y, s["ci_low"], s["ci_high"], color=colors, linewidth=2.5)
    ax.scatter(s["mean_pnl_pp"], y, color=colors, zorder=3, s=40)
    ax.axvline(0, color="black", linewidth=0.8)
    for yi, (k, r) in zip(y, s.iterrows()):
        ax.annotate(f"n={int(r.n_trades)}, {int(r.n_events)} events", (r.ci_high, yi), xytext=(6, -3),
                    textcoords="offset points", fontsize=8, color="#555")
    ax.set_yticks(list(y), [LABELS.get(k, k) for k in order])
    ax.set_xlabel("Mean net P&L per trade (pp per share), 95% CI clustered by event")
    ax.set_title(title, loc="left", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    fig.text(0.01, 0.005, note, fontsize=7, color="grey")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def build_report(cfg: dict, period: str, n_variants: int = 1,
                 out_dir: Path | None = None) -> dict[str, pd.DataFrame]:
    log = stats.split(io.load("trades_log", cfg), "entry_ts", cfg, period)
    try:
        shocks = stats.split(io.load("shocks", cfg), "t0", cfg, period)
    except FileNotFoundError:
        shocks = None
    summary = stats.summarize(log, cfg)
    hyp = hypothesis_table(log, cfg, shocks=shocks, n_variants=n_variants)
    costs = cost_sensitivity(log, cfg)

    source = cfg["data"]["source"]
    out = Path(out_dir or io.ROOT / cfg["data"]["out_dir"] / source / f"results_{period}")
    out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(out / "summary.csv")
    hyp.to_csv(out / "hypotheses.csv", index=False)
    costs.to_csv(out / "costs.csv")
    synth = "SYNTHETIC FAKE TRADE LOGS: pipeline check only, not results. " if source == "synthetic" else ""
    note = (f"{synth}Period: {period}. Net of 1x costs. Bonferroni over {n_variants} variant(s). "
            f"train_end={cfg['evaluation']['train_end']}, hold-out={cfg['evaluation']['holdout_category']}.")
    (out / "results.md").write_text(
        f"# Results: {period}\n\n{note}\n\n## Strategies\n\n{_md(summary.round(3).reset_index())}\n\n"
        f"## Hypotheses\n\n{_md(hyp.round(4))}\n\n"
        f"## Cost sensitivity\n\n{_md(costs.round(3).reset_index())}\n")
    plot_strategies(summary, out / "strategies.png",
                    "Fading the shock: net P&L per trade by entry rule", note)
    return dict(summary=summary, hypotheses=hyp, costs=costs)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--period", choices=["train", "test", "holdout"], default="train")
    p.add_argument("--n-variants", type=int, default=1,
                   help="number of parameter/strategy variants tried before the lock")
    args = p.parse_args(argv)
    tables = build_report(io.load_config(), args.period, args.n_variants)
    with pd.option_context("display.width", 200, "display.max_columns", 30):
        for name, t in tables.items():
            print(f"\n== {name}\n{t.round(3)}")


if __name__ == "__main__":
    main()
