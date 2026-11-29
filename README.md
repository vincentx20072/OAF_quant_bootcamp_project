# Fading the Shock

Do shocks on one leg of a Polymarket multi-outcome event revert more when the other
legs don't move with them? Four people build it in parallel. The full brief, the
definitions and the team rules are in [CLAUDE.md](CLAUDE.md).

The earlier mini-project, **Overnight vs Intraday** (US stock returns split close→open
vs open→close, plus factor strategies), lives in [`overnight-intraday/`](overnight-intraday/)
as its own self-contained Python project.

## Setup (everyone, at the kickoff)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q        # contract tests pass; acceptance tests show as skipped
git checkout -b p2-signals   # your own branch: p1-data, p2-signals, p3-backtest, p4-evaluation
```

## Your job in one line

Make your file in `tests/acceptance/` pass by filling in your folder under `src/fts/`,
using synthetic data until gate G1. Run `pytest -q tests/acceptance/test_p2_signals.py`
(your file) as you go.

## Layout

```
config.yaml            every parameter (shared keys)
CLAUDE.md              shared brief, loaded by every Claude Code session
src/fts/schemas.py     the data contract (shared)
src/fts/synthetic.py   synthetic events + expected answers (shared)
src/fts/io.py          load()/save(); switches synthetic -> real at G1 (shared)
src/fts/data/          P1
src/fts/signals/       P2
src/fts/backtest/      P3
src/fts/evaluation/    P4
tests/test_contract.py shared contract tests (must always pass)
tests/acceptance/      one file per role: your definition of done
full-analysis/         completed end-to-end analysis
overnight-intraday/    earlier mini-project (separate)
```
