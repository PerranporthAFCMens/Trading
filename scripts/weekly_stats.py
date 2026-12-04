"""Compute performance for the last N days (default 7) as JSON, for the weekly review."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from common import load, value_portfolio


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=a.days)
    snaps = load("snapshots.json", [])
    prices = load("prices.json")
    trades = load("trades.json", [])
    out = {"period": {"from": start.isoformat(), "to": end.isoformat()}, "portfolios": {}}
    before = [s for s in snaps if ts(s["ts"]) <= start] or snaps[:1]
    s0 = before[-1]
    cfg, pfs = load("config.json"), load("portfolios.json")
    units = cfg["start"]["benchmark_units"]
    bench_px = {"stocks": prices["bench"][cfg["benchmarks"]["stocks_index"]["yahoo"]]["price_gbp"],
                "crypto": prices["crypto"][cfg["benchmarks"]["crypto"]["symbol"]]["price_gbp"]}
    for k in ("stocks", "crypto"):
        p0, p1 = s0[k], value_portfolio(pfs[k], prices, k)[0]
        b0, b1 = s0.get(k + "_bench", p0), units[k] * bench_px[k]
        out["portfolios"][k] = {"start_value": round(p0, 2), "end_value": round(p1, 2), "return_pct": round((p1 / p0 - 1) * 100, 2),
                                "benchmark_return_pct": round((b1 / b0 - 1) * 100, 2),
                                "excess_pct": round(((p1 / p0) - (b1 / b0)) * 100, 2),
                                "since_start_pct": round((p1 / 5000 - 1) * 100, 2),
                                "benchmark_since_start_pct": round((b1 / 5000 - 1) * 100, 2)}
    week = [t for t in trades if ts(t["ts"]) >= start]
    rows, by_cat = [], defaultdict(lambda: {"n": 0, "wins": 0, "pnl": 0.0})
    for t in week:
        now_p = prices[t["portfolio"]].get(t["symbol"], {}).get("price_gbp")
        if t["side"] == "buy" and now_p:
            move = (now_p / t["price_gbp"] - 1) * 100
            outcome = move  # a buy wins if price rose since
        elif t["side"] == "sell" and now_p:
            move = (now_p / t["price_gbp"] - 1) * 100
            outcome = -move  # a sell wins if price fell since
        else:
            move = outcome = None
        r = {k: t[k] for k in ("id", "ts", "portfolio", "side", "symbol", "category", "gbp_value", "reason")}
        r.update(price_then=t["price_gbp"], price_now=now_p,
                 move_since_pct=round(move, 2) if move is not None else None,
                 outcome_pct=round(outcome, 2) if outcome is not None else None,
                 realised_pnl_gbp=t.get("realised_pnl_gbp"))
        rows.append(r)
        if outcome is not None:
            c = by_cat[t["category"]]
            c["n"] += 1
            c["wins"] += outcome > 0
            c["pnl"] += t["gbp_value"] * outcome / 100
    out["trades"] = rows
    out["by_category"] = {k: {"trades": v["n"], "hit_rate_pct": round(v["wins"] / v["n"] * 100), "approx_pnl_gbp": round(v["pnl"], 2)}
                          for k, v in by_cat.items()}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
