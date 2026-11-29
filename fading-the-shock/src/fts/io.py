"""One way in and out for every table. SHARED FILE (see CLAUDE.md).

Everyone reads with load(name) and writes with save(df, name). While
config.yaml has data.source: synthetic, load() serves the synthetic tables, so
all four roles work at once. At gate G1, P1 flips it to real and nobody else
changes a line of code.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from . import synthetic
from .schemas import validate

ROOT = Path(__file__).resolve().parents[2]


def load_config(path: str | Path | None = None) -> dict:
    with open(path or ROOT / "config.yaml") as f:
        return yaml.safe_load(f)


def _out_path(name: str, cfg: dict) -> Path:
    return ROOT / cfg["data"]["out_dir"] / cfg["data"]["source"] / f"{name}.parquet"


def load(name: str, cfg: dict | None = None, prefer_outputs: bool = True) -> pd.DataFrame:
    """Load a table by schema name.

    prefer_outputs: if a role has already saved this table (e.g. P2's shocks)
    for the current source, return that instead of the synthetic stand-in.
    """
    cfg = cfg or load_config()
    out = _out_path(name, cfg)
    if prefer_outputs and out.exists():
        return validate(pd.read_parquet(out), name)
    if cfg["data"]["source"] == "synthetic":
        return validate(synthetic.make_dataset()[name], name)
    path = ROOT / cfg["data"]["real_dir"] / cfg["data"]["release"] / f"{name}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: has P1 published release {cfg['data']['release']}?")
    return validate(pd.read_parquet(path), name)


def save(df: pd.DataFrame, name: str, cfg: dict | None = None) -> Path:
    """Validate against the contract, then write to the outputs folder for the current source."""
    cfg = cfg or load_config()
    validate(df, name)
    out = _out_path(name, cfg)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return out
