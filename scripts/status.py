"""Print the current state of both portfolios versus their benchmarks (for the review agent)."""
from common import load, value_portfolio


def main():
    cfg, prices, pfs = load("config.json"), load("prices.json"), load("portfolios.json")
    snaps = load("snapshots.json", [])
    print(f"Prices updated {prices['updated']}  GBPUSD {prices['fx']['GBPUSD']}")
    if prices.get("errors"):
        print("Price errors:", "; ".join(prices["errors"][:10]))
    for kind in ("stocks", "crypto"):
        pf = pfs[kind]
        total, hv, missing = value_portfolio(pf, prices, kind)
        start = cfg["starting_cash_gbp"]
        bench = snaps[-1].get(kind + "_bench") if snaps else None
        print(f"\n== {kind.upper()}  value £{total:,.2f} ({(total/start-1)*100:+.2f}%)  cash £{pf['cash']:,.2f}  "
              f"benchmark £{bench if bench is not None else 0:,.2f} ({((bench or start)/start-1)*100:+.2f}%)  "
              f"realised £{pf.get('realised_pnl',0):,.2f}  fees £{pf.get('fees_paid',0):,.2f}")
        for sym, h in sorted(pf["holdings"].items(), key=lambda kv: -kv[1]["qty"] * (prices[kind].get(kv[0], {}).get("price_gbp") or 0)):
            p = prices[kind].get(sym, {})
            val = h["qty"] * (p.get("price_gbp") or 0)
            pnl = val - h["cost_gbp"]
            print(f"  {sym:<7} qty {h['qty']:.6f}  value £{val:,.2f} ({val/total*100:4.1f}%)  cost £{h['cost_gbp']:,.2f}  "
                  f"P&L £{pnl:+,.2f} ({(pnl/h['cost_gbp']*100 if h['cost_gbp'] else 0):+.1f}%)  day {p.get('change_pct',0):+.2f}%")
        if missing:
            print("  missing prices:", missing)


if __name__ == "__main__":
    main()
