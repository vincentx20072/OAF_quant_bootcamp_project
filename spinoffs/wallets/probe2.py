"""Probe 2: time filters and taker-only behaviour of /v2/trades?user=."""
import sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "niche-research"))
from fading.api import DATA_API, get_json

CID = "0x1480b819d03d4b6388d70e848b0384adf38c38d955cb783cdbcf6d4a436dee14"
page = get_json(f"{DATA_API}/trades", {"condition": CID, "limit": 1000})
rows = page["data"]
cnt = collections.Counter(r["proxy_wallet"] for r in rows)
w, n = cnt.most_common(1)[0]
t_lo, t_hi = rows[-1]["timestamp"], rows[0]["timestamp"]
print("wallet", w, "has", n, "taker trades in first condition page; span", t_lo, t_hi)

base = get_json(f"{DATA_API}/trades", {"user": w, "limit": 3})["data"]
print("user newest ts:", [r["timestamp"] for r in base])
for k in ("end", "before", "max_ts", "to", "end_ts", "timestamp_lte"):
    d = get_json(f"{DATA_API}/trades", {"user": w, "limit": 3, k: t_hi})["data"]
    print(f"  param {k}={t_hi}: ts {[r['timestamp'] for r in d]}")
both = get_json(f"{DATA_API}/trades", {"user": w, "condition": CID, "limit": 1000})
d = both["data"]
print("user+condition: n", len(d), "conditions", {r["condition_id"][:10] for r in d},
      "ts span", (d[-1]["timestamp"], d[0]["timestamp"]) if d else None, "has_more", both["pagination"].get("has_more"))
in_window = [r for r in d if t_lo <= r["timestamp"] <= t_hi]
print("user+condition rows inside the condition page's time span:", len(in_window), "vs", n, "from condition query")
for k in ("taker_only",):
    for v in ("true", "false"):
        dd = get_json(f"{DATA_API}/trades", {"user": w, "condition": CID, "limit": 1000, k: v})["data"]
        print(f"  {k}={v}: n {len([r for r in dd if t_lo <= r['timestamp'] <= t_hi])} in window")
