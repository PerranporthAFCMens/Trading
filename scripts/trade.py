"""Execute a fictional trade against the latest prices in data/prices.json.

Examples:
  python scripts/trade.py --portfolio stocks --side buy --symbol NVDA --gbp 600 \
      --category Momentum --reason "Why, backed by research" --source https://... --research R0003
  python scripts/trade.py --portfolio crypto --side sell --symbol SOL --all --category "Stop loss" --reason "..."
Rules: long only, no leverage, cash cannot go below zero, fees from config.json.
"""
import argparse
import sys
from datetime import datetime, timezone

from common import load, save, now_iso


def fail(msg):
    print(f"REFUSED: {msg}", file=sys.stderr)
    sys.exit(2)


def main():
    cfg = load("config.json")
    ap = argparse.ArgumentParser()
    ap.add_argument("--portfolio", required=True, choices=["stocks", "crypto"])
    ap.add_argument("--side", required=True, choices=["buy", "sell"])
    ap.add_argument("--symbol", required=True)
    amt = ap.add_mutually_exclusive_group(required=True)
    amt.add_argument("--gbp", type=float, help="GBP to spend (buy) or GBP of holding to sell")
    amt.add_argument("--qty", type=float)
    amt.add_argument("--all", action="store_true", help="sell the whole position")
    ap.add_argument("--category", required=True, choices=cfg["trade_categories"])
    ap.add_argument("--reason", required=True)
    ap.add_argument("--source", action="append", default=[], help="URL backing the reason (repeatable)")
    ap.add_argument("--research", help="research note id, e.g. R0004")
    ap.add_argument("--confidence", choices=["low", "medium", "high"], default="medium")
    ap.add_argument("--horizon", default="weeks", help="expected holding period, e.g. days, weeks, months")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if len(a.reason.strip()) < 40:
        fail("reason must explain the trade in at least a sentence")
    if not a.source and not a.research:
        fail("every trade needs at least one --source URL or a --research note id")

    prices = load("prices.json")
    pfs = load("portfolios.json")
    universe = load("universe.json")
    trades = load("trades.json", [])
    sym = a.symbol.upper()
    meta = next((u for u in universe[a.portfolio] if u["symbol"] == sym), None)
    if not meta:
        fail(f"{sym} is not in the {a.portfolio} universe (add it to data/universe.json; it will be priced on the next hourly update)")
    q = prices[a.portfolio].get(sym)
    if not q:
        fail(f"no price yet for {sym}")
    if q.get("stale"):
        fail(f"price for {sym} is stale; wait for the next price update")
    upd = datetime.fromisoformat(prices["updated"].replace("Z", "+00:00"))
    age_h = (datetime.now(timezone.utc) - upd).total_seconds() / 3600
    if age_h > 6:
        fail(f"prices are {age_h:.1f}h old; the hourly price workflow may be failing")

    price = q["price_gbp"]
    fee_rate = cfg["fees_pct"][a.portfolio] / 100
    pf = pfs[a.portfolio]
    h = pf["holdings"].get(sym)
    rec = {"id": f"T{len(trades) + 1:04d}", "ts": now_iso(), "portfolio": a.portfolio, "side": a.side,
           "symbol": sym, "name": meta.get("name", sym), "category": a.category, "reason": a.reason.strip(),
           "sources": a.source, "research_id": a.research, "confidence": a.confidence, "horizon": a.horizon,
           "price_gbp": price, "price_native": q["price"], "currency": q["currency"],
           "price_time": q.get("market_time"), "fx_gbpusd": prices["fx"]["GBPUSD"]}

    if a.side == "buy":
        if a.all:
            fail("--all is only for sells")
        gross = a.gbp if a.gbp is not None else a.qty * price * (1 + fee_rate)
        if gross <= 0:
            fail("amount must be positive")
        if gross < cfg["min_trade_gbp"]:
            fail(f"minimum trade is £{cfg['min_trade_gbp']}")
        if gross > pf["cash"] + 1e-6:
            fail(f"not enough cash: £{pf['cash']:.2f} available, £{gross:.2f} needed")
        fee = gross * fee_rate
        qty = (gross - fee) / price
        pf["cash"] -= gross
        if h:
            h["qty"] += qty
            h["cost_gbp"] += gross
        else:
            pf["holdings"][sym] = {"qty": qty, "cost_gbp": gross, "opened": rec["ts"]}
        rec.update(qty=qty, gbp_value=round(gross, 2), fee_gbp=round(fee, 2))
    else:
        if not h:
            fail(f"no {sym} position to sell")
        qty = h["qty"] if a.all else (a.qty if a.qty is not None else a.gbp / price)
        if qty <= 0 or qty > h["qty"] * (1 + 1e-9):
            fail(f"can sell at most {h['qty']:.8f} {sym}")
        qty = min(qty, h["qty"])
        proceeds = qty * price
        fee = proceeds * fee_rate
        avg_cost = h["cost_gbp"] / h["qty"]
        pnl = proceeds - fee - avg_cost * qty
        pf["cash"] += proceeds - fee
        pf["realised_pnl"] = pf.get("realised_pnl", 0) + pnl
        h["cost_gbp"] -= avg_cost * qty
        h["qty"] -= qty
        if h["qty"] * price < 0.01:
            del pf["holdings"][sym]
        rec.update(qty=qty, gbp_value=round(proceeds, 2), fee_gbp=round(fee, 2),
                   realised_pnl_gbp=round(pnl, 2), avg_cost_gbp=avg_cost)
    pf["fees_paid"] = pf.get("fees_paid", 0) + fee
    rec["cash_after"] = round(pf["cash"], 2)

    print(f"{'DRY RUN ' if a.dry_run else ''}{rec['id']} {a.side.upper()} {qty:.6f} {sym} @ £{price:,.4f} "
          f"= £{rec['gbp_value']:,.2f} (fee £{fee:.2f}); {a.portfolio} cash now £{pf['cash']:,.2f}")
    if not a.dry_run:
        trades.append(rec)
        save("trades.json", trades)
        save("portfolios.json", pfs)


if __name__ == "__main__":
    main()
