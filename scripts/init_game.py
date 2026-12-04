"""Start the game: £5,000 cash in each portfolio and benchmark units fixed at today's prices.
Refuses to run twice unless --force is given (which wipes trades and history of the game)."""
import argparse
import sys

from common import load, save, now_iso


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    cfg = load("config.json")
    if cfg.get("start") and not a.force:
        sys.exit("Game already started at " + cfg["start"]["ts"])
    prices = load("prices.json")
    spx = prices["bench"][cfg["benchmarks"]["stocks_index"]["yahoo"]]["price_gbp"]
    btc = prices["crypto"][cfg["benchmarks"]["crypto"]["symbol"]]["price_gbp"]
    cash = cfg["starting_cash_gbp"]
    cfg["start"] = {"ts": now_iso(), "benchmark_units": {"stocks": cash / spx, "crypto": cash / btc},
                    "benchmark_start_prices_gbp": {"stocks": spx, "crypto": btc}}
    save("config.json", cfg)
    save("portfolios.json", {k: {"cash": float(cash), "holdings": {}, "realised_pnl": 0.0, "fees_paid": 0.0}
                             for k in ("stocks", "crypto")})
    save("trades.json", [])
    save("snapshots.json", [{"ts": cfg["start"]["ts"], "stocks": cash, "crypto": cash, "stocks_cash": cash,
                             "crypto_cash": cash, "stocks_bench": cash, "crypto_bench": cash}])
    for f in ("research.json", "reviews.json"):
        if load(f) is None or a.force:
            save(f, [])
    print("Game started", cfg["start"])


if __name__ == "__main__":
    main()
