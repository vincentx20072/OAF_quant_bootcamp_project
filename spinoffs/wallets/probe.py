"""Probe: what the Data API gives per wallet. Findings go in PROBE.md."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "niche-research"))
import requests
from fading.api import DATA_API

CID = "0x1480b819d03d4b6388d70e848b0384adf38c38d955cb783cdbcf6d4a436dee14"
V1 = "https://data-api.polymarket.com"

def show(label, url, params):
    r = requests.get(url, params=params, timeout=60)
    print(f"\n== {label}: {r.status_code} {r.url}")
    try:
        j = r.json()
    except Exception:
        print(r.text[:300]); return None
    rows = j.get("data") if isinstance(j, dict) else j
    if isinstance(j, dict):
        print("top keys:", sorted(j.keys()), "| pagination:", j.get("pagination"))
    if rows:
        print("n rows:", len(rows), "| row keys:", sorted(rows[0].keys()))
        print("first ts:", rows[0].get("timestamp"), "last ts:", rows[-1].get("timestamp"))
    else:
        print(str(j)[:300])
    return rows

rows = show("v2 trades by condition", f"{DATA_API}/trades", {"condition": CID, "limit": 5})
w = rows[0]["proxy_wallet"]
show("v2 trades by user", f"{DATA_API}/trades", {"user": w, "limit": 5})
show("v1 trades by user", f"{V1}/trades", {"user": w, "limit": 5})
show("v1 activity by user", f"{V1}/activity", {"user": w, "limit": 5})
show("v1 activity by user, sortDirection ASC", f"{V1}/activity", {"user": w, "limit": 5, "sortDirection": "ASC"})
show("v1 activity, end filter", f"{V1}/activity", {"user": w, "limit": 5, "end": int(rows[0]["timestamp"]) - 86400 * 30})
