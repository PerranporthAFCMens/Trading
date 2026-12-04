"""Shared helpers for the paper-trading game. Standard library only."""
import json
import os
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")


def path(name):
    return os.path.join(DATA, name)


def load(name, default=None):
    p = path(name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(name, obj):
    p = path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, p)


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def price_gbp(prices, portfolio, symbol):
    """Latest GBP price for a symbol in 'stocks' or 'crypto', or None."""
    entry = prices.get(portfolio, {}).get(symbol)
    if not entry:
        return None
    return entry.get("price_gbp")


def value_portfolio(pf, prices, kind):
    """Return (total_value_gbp, holdings_value_gbp, missing_symbols)."""
    hv = 0.0
    missing = []
    for sym, h in pf["holdings"].items():
        p = price_gbp(prices, kind, sym)
        if p is None:
            p = h.get("last_price_gbp") or (h["cost_gbp"] / h["qty"] if h["qty"] else 0)
            missing.append(sym)
        hv += h["qty"] * p
    return pf["cash"] + hv, hv, missing
