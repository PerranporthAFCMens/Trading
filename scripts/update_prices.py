"""Fetch latest prices, keep daily price history, and record a portfolio snapshot.

Runs hourly in GitHub Actions (the Claude cloud sandbox cannot reach price APIs).
Sources: Yahoo Finance chart API (stocks, ETFs, S&P 500, FX history),
Stooq (stock fallback), Kraken public API (crypto and GBP/USD).
"""
import csv
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from common import load, save, now_iso, value_portfolio

UA = {"User-Agent": "Mozilla/5.0 (paper-trading-game price updater)"}


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


# ---------- Kraken ----------
def kraken_ticker(pair):
    js = json.loads(get(f"https://api.kraken.com/0/public/Ticker?pair={pair}"))
    if js.get("error"):
        raise RuntimeError(f"{pair}: {js['error']}")
    v = next(iter(js["result"].values()))
    return float(v["c"][0]), float(v["o"])


def kraken_daily(pair, days=365):
    js = json.loads(get(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=1440"))
    if js.get("error"):
        raise RuntimeError(f"{pair}: {js['error']}")
    rows = next(v for k, v in js["result"].items() if k != "last")
    return [(day(int(r[0])), float(r[4])) for r in rows][-days:]


# ---------- Yahoo / Stooq ----------
def yahoo_chart(sym, rng="5d"):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range={rng}&interval=1d"
    js = json.loads(get(url))
    res = js["chart"]["result"][0]
    meta = res["meta"]
    closes = res["indicators"]["quote"][0]["close"]
    series = [(day(t), c) for t, c in zip(res.get("timestamp", []), closes) if c is not None]
    mt = int(meta.get("regularMarketTime", time.time()))
    prev = meta.get("previousClose") or meta.get("chartPreviousClose") or meta["regularMarketPrice"]
    # chartPreviousClose is the close before the whole range; use the prior daily bar instead
    earlier = [c for d, c in series if d < day(mt)]
    if earlier:
        prev = earlier[-1]
    return {
        "price": float(meta["regularMarketPrice"]),
        "prev_close": float(prev),
        "market_time": mt,
        "currency": meta.get("currency", "USD"),
        "series": series,
    }


def stooq_quote(sym):
    s = sym.lower().replace("-", ".") + ".us"
    text = get(f"https://stooq.com/q/l/?s={s}&f=sd2t2ohlc&h&e=csv")
    row = next(csv.DictReader(io.StringIO(text)))
    price = float(row["Close"])
    return {"price": price, "prev_close": float(row["Open"]), "market_time": int(time.time()),
            "currency": "USD", "series": []}


def stock_quote(sym):
    try:
        return yahoo_chart(sym), "yahoo"
    except Exception as e:  # noqa: BLE001
        print(f"yahoo failed {sym}: {e}", file=sys.stderr)
        return stooq_quote(sym), "stooq"


def upsert(series, d, v):
    if series and series[-1][0] == d:
        series[-1] = [d, v]
    elif not series or series[-1][0] < d:
        series.append([d, v])


def main():
    universe = load("universe.json")
    config = load("config.json")
    old = load("prices.json", {}) or {}
    hist = load("price_history.json", {"stocks": {}, "crypto": {}, "bench": {}, "fx": {}})
    errors = []

    # FX: GBP/USD (USD per GBP)
    try:
        gbpusd, _ = kraken_ticker("GBPUSD")
    except Exception as e:  # noqa: BLE001
        errors.append(f"fx kraken: {e}")
        try:
            gbpusd = yahoo_chart("GBPUSD=X")["price"]
        except Exception as e2:  # noqa: BLE001
            errors.append(f"fx yahoo: {e2}")
            gbpusd = old.get("fx", {}).get("GBPUSD", 1.27)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # FX history for converting backfilled stock prices
    fxh = hist.setdefault("fx", {}).setdefault("GBPUSD", [])
    if len(fxh) < 20:
        try:
            fxh[:] = [[d, c] for d, c in yahoo_chart("GBPUSD=X", "1y")["series"]]
        except Exception as e:  # noqa: BLE001
            errors.append(f"fx history: {e}")
    upsert(fxh, today, gbpusd)
    fx_by_day = dict((d, v) for d, v in fxh)

    def fx_on(d):
        if d in fx_by_day:
            return fx_by_day[d]
        earlier = [k for k in fx_by_day if k <= d]
        return fx_by_day[max(earlier)] if earlier else gbpusd

    # EUR/GBP (GBP per EUR), only needed for euro-listed watch symbols
    eurgbp = old.get("fx", {}).get("EURGBP")
    try:
        eurgbp, _ = kraken_ticker("EURGBP")
    except Exception as e:  # noqa: BLE001
        errors.append(f"fx eurgbp: {e}")

    prices = {"updated": now_iso(), "fx": {"GBPUSD": gbpusd, "EURGBP": eurgbp}, "stocks": {}, "crypto": {}, "bench": {}, "watch": {}, "errors": errors}

    def to_gbp(ccy, d=None):
        """Divisor that turns a price in ccy into GBP."""
        if ccy == "USD":
            return fx_on(d) if d else gbpusd
        if ccy in ("GBp", "GBX"):
            return 100.0
        if ccy == "EUR" and eurgbp:
            return 1 / eurgbp
        return 1.0

    def do_stock(sym, bucket, hist_bucket, backfill_range="1y"):
        try:
            q, src = stock_quote(sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
            if sym in old.get(bucket, {}):
                stale = dict(old[bucket][sym])
                stale["stale"] = True
                prices[bucket][sym] = stale
            return
        rate = to_gbp(q["currency"])
        prices[bucket][sym] = {
            "price": q["price"], "currency": q["currency"], "price_gbp": round(q["price"] / rate, 6),
            "prev_close": q["prev_close"], "change_pct": round((q["price"] / q["prev_close"] - 1) * 100, 3) if q["prev_close"] else 0,
            "market_time": datetime.fromtimestamp(q["market_time"], timezone.utc).isoformat().replace("+00:00", "Z"),
            "source": src,
        }
        h = hist.setdefault(hist_bucket, {}).setdefault(sym, [])
        if len(h) < 20 and src == "yahoo":
            try:
                series = yahoo_chart(sym, backfill_range)["series"]
                h[:] = [[d, round(c / to_gbp(q["currency"], d), 6)] for d, c in series]
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} backfill: {e}")
        upsert(h, day(q["market_time"]), prices[bucket][sym]["price_gbp"])

    for s in universe["stocks"]:
        do_stock(s["symbol"], "stocks", "stocks")
    do_stock(config["benchmarks"]["stocks_index"]["yahoo"], "bench", "bench")

    def do_crypto(c, bucket, hist_bucket):
        sym, pair = c["symbol"], c["kraken_pair"]
        try:
            last, opn = kraken_ticker(pair)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sym}: {e}")
            if sym in old.get(bucket, {}):
                stale = dict(old[bucket][sym])
                stale["stale"] = True
                prices[bucket][sym] = stale
            return
        prices[bucket][sym] = {
            "price": last, "currency": "USD", "price_gbp": round(last / gbpusd, 8),
            "prev_close": opn, "change_pct": round((last / opn - 1) * 100, 3) if opn else 0,
            "market_time": now_iso(), "source": "kraken",
        }
        h = hist.setdefault(hist_bucket, {}).setdefault(sym, [])
        if len(h) < 20:
            try:
                h[:] = [[d, round(cl / fx_on(d), 8)] for d, cl in kraken_daily(pair)]
            except Exception as e:  # noqa: BLE001
                errors.append(f"{sym} backfill: {e}")
        upsert(h, today, prices[bucket][sym]["price_gbp"])
        time.sleep(0.4)  # stay well inside Kraken's public rate limit

    for c in universe["crypto"]:
        do_crypto(c, "crypto", "crypto")

    # Extra symbols priced for reference only (not tradable in the game)
    watch = load("watchlist.json", {}) or {}
    for s in watch.get("stocks", []):
        do_stock(s["symbol"], "watch", "watch")
    for c in watch.get("crypto", []):
        do_crypto(c, "watch", "watch")

    save("prices.json", prices)
    save("price_history.json", hist)

    # Snapshot of both portfolios and their benchmarks
    pfs = load("portfolios.json")
    if pfs and config.get("start"):
        snap = {"ts": prices["updated"]}
        for kind in ("stocks", "crypto"):
            total, hv, _ = value_portfolio(pfs[kind], prices, kind)
            snap[kind] = round(total, 2)
            snap[kind + "_cash"] = round(pfs[kind]["cash"], 2)
        bs = config["start"]["benchmark_units"]
        spx = prices["bench"].get(config["benchmarks"]["stocks_index"]["yahoo"], {}).get("price_gbp")
        btc = prices["crypto"].get(config["benchmarks"]["crypto"]["symbol"], {}).get("price_gbp")
        if spx:
            snap["stocks_bench"] = round(bs["stocks"] * spx, 2)
        if btc:
            snap["crypto_bench"] = round(bs["crypto"] * btc, 2)
        snaps = load("snapshots.json", [])
        snaps.append(snap)
        save("snapshots.json", snaps)

    print(f"Updated {len(prices['stocks'])} stocks, {len(prices['crypto'])} crypto, GBPUSD {gbpusd}; {len(errors)} errors")
    for e in errors:
        print("  ", e)


if __name__ == "__main__":
    main()
