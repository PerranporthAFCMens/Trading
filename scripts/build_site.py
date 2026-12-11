"""Bundle the dashboard and all game data into one self-contained HTML file: dist/dashboard.html."""
import json
import os
from datetime import datetime, timedelta, timezone

from common import ROOT, load, now_iso


def thin(snaps, keep_recent_days=7, max_points=1500):
    if len(snaps) <= max_points:
        return snaps
    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_recent_days)).isoformat()
    old = [s for s in snaps if s["ts"] < cutoff]
    new = [s for s in snaps if s["ts"] >= cutoff]
    step = max(1, len(old) // max(1, max_points - len(new)))
    return old[::step] + new


def main():
    hist = load("price_history.json", {}) or {}
    data = {
        "built": now_iso(),
        "config": load("config.json"),
        "universe": load("universe.json"),
        "prices": load("prices.json", {"stocks": {}, "crypto": {}, "bench": {}, "fx": {}}),
        "portfolios": load("portfolios.json"),
        "trades": load("trades.json", []),
        "snapshots": thin(load("snapshots.json", [])),
        "research": load("research.json", []),
        "reviews": load("reviews.json", []),
        "history": {k: {s: v[-365:] for s, v in hist.get(k, {}).items()} for k in ("stocks", "crypto", "watch")},
        "vault": load("vault.json"),
        "kvault": load("kraken_vault.json"),
    }
    blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")
    tpl = open(os.path.join(ROOT, "site", "template.html"), encoding="utf-8").read()
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", "dashboard.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(tpl.replace("__DATA__", blob))
    print(f"wrote {out} ({os.path.getsize(out) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
