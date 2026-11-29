"""P4 — train/test design and the parameter lock (tasks E1, E2, gate G3). Owner: P4.

Protocol
1. E1, before G2: choose evaluation.train_end and evaluation.holdout_category with
   ``propose_split``. It reads only shock times, categories and whether CR_5 is valid,
   never prices after a shock, P&L or labels, so choosing the cut cannot be steered by
   results.
2. Train period only: P2/P3 tune k, the CR threshold and exhaustion on training data.
   Every variant tried is counted (it feeds the Bonferroni adjustment in the H1-H4 table).
3. G3: set params_locked: true in config.yaml, commit, run ``preflight_lock`` until it
   reports no problems, then tag:  git tag -a params-locked -m "parameters locked"
4. Day 9: open test and hold-out once with ``fts.evaluation.report --period test`` /
   ``--period holdout``. ``stats.split`` refuses if config parameters differ from the tag.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from ..io import ROOT
from .stats import LOCK_TAG, _git, lock_tag_exists


def propose_split(shocks: pd.DataFrame, train_frac: float = 0.7) -> dict:
    """Propose train_end so that about ``train_frac`` of shocks fall in training.

    The cut is snapped to the end of a UTC day. Reports how many events straddle the cut
    (their shocks fall on both sides; a straddling event shares its event effect across
    train and test, so a cut with few straddlers is better) and the shock count per
    category, to pick a hold-out category from. Uses only t0, event_id, category, cr_5.
    """
    if not 0 < train_frac < 1:
        raise ValueError("train_frac must be in (0, 1)")
    t0 = shocks["t0"].sort_values()
    if t0.empty:
        raise ValueError("no shocks")
    cut = t0.quantile(train_frac).normalize() + pd.Timedelta(days=1) - pd.Timedelta(minutes=1)
    side = shocks.assign(train=shocks["t0"] <= cut)
    per_event = side.groupby("event_id")["train"].agg(["min", "max"])
    straddling = int((per_event["min"] != per_event["max"]).sum())
    cats = (side.groupby("category")
                .agg(shocks=("shock_id", "size"), events=("event_id", "nunique"))
                .assign(share=lambda d: d["shocks"] / d["shocks"].sum())
                .sort_values("shocks", ascending=False))
    train = side[side["train"]]
    return dict(
        train_end=str(cut),
        n_shocks_train=int(len(train)),
        n_shocks_test=int((~side["train"]).sum()),
        n_valid_cr5_train=int(train["cr_5"].notna().sum()),  # gate G2 needs >= 100
        straddling_events=straddling,
        categories=cats,
    )


def preflight_lock(config_path: Path | None = None, root: Path = ROOT) -> list[str]:
    """Problems that must be fixed before tagging params-locked (empty list = ready)."""
    path = Path(config_path or root / "config.yaml")
    cfg = yaml.safe_load(path.read_text())
    ev = cfg["evaluation"]
    problems = []
    if ev.get("train_end") is None:
        problems.append("evaluation.train_end is not set")
    if ev.get("holdout_category") is None:
        problems.append("evaluation.holdout_category is not set")
    if not ev.get("params_locked"):
        problems.append("evaluation.params_locked is not true")
    if cfg["data"].get("source") != "real":
        problems.append("data.source is not 'real' (gate G1 not passed)")
    if _git(["diff", "--quiet", "HEAD", "--", path.name], root).returncode != 0:
        problems.append(f"{path.name} has uncommitted changes: commit it before tagging")
    if lock_tag_exists(root):
        problems.append(f"tag {LOCK_TAG!r} already exists: the parameters were already locked")
    return problems


def main() -> None:
    """python -m fts.evaluation.protocol: print what still blocks the G3 lock."""
    problems = preflight_lock()
    if problems:
        print("Not ready to lock:\n- " + "\n- ".join(problems))
        raise SystemExit(1)
    print(f'Ready. Run: git tag -a {LOCK_TAG} -m "parameters locked" && git push origin {LOCK_TAG}')


if __name__ == "__main__":
    main()
