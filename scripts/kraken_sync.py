"""Read Adam's real Kraken account (read-only API key) and seal a P&L summary into data/kraken_vault.json.

Runs in GitHub Actions only (the Claude sandbox cannot reach Kraken). Needs secrets
KRAKEN_API_KEY, KRAKEN_API_SECRET and PORTFOLIO_PASSPHRASE; does nothing if any is missing.
Only Balance and Ledgers are called: no trading, no withdrawals. Nothing in plaintext is written.

Cost basis is an average-cost pool per asset (close to HMRC's section 104 pooling, but
ignoring the same-day and 30-day rules), in GBP. USD legs convert at that day's GBP/USD;
crypto-to-crypto trades and crypto deposits use that day's GBP close from price_history.json.
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load, save, now_iso  # noqa: E402

API = "https://api.kraken.com"
FIAT = {"GBP", "USD", "EUR"}
ALIAS = {"XXBT": "BTC", "XBT": "BTC", "XETH": "ETH", "ZGBP": "GBP", "ZUSD": "USD", "ZEUR": "EUR", "XXDG": "DOGE",
         "XXRP": "XRP", "XLTC": "LTC", "XXLM": "XLM", "XETC": "ETC", "XZEC": "ZEC", "XXMR": "XMR", "XMLN": "MLN", "XREP": "REP"}


def norm(asset):
    """XXBT -> BTC, SOL.S -> SOL, ETH2.S -> ETH, GBP.HOLD -> GBP."""
    a = asset.split(".")[0]
    a = ALIAS.get(a, a)
    if a == "ETH2":
        a = "ETH"
    if len(a) == 4 and a[0] in "XZ" and a[1:] in FIAT | {"BTC", "ETH"}:
        a = a[1:]
    return a


def sign(path, data, secret):
    post = urllib.parse.urlencode(data)
    msg = path.encode() + hashlib.sha256((str(data["nonce"]) + post).encode()).digest()
    return base64.b64encode(hmac.new(base64.b64decode(secret), msg, hashlib.sha512).digest()).decode()


def private(method, key, secret, **params):
    path = f"/0/private/{method}"
    data = {"nonce": str(time.time_ns() // 1000), **params}
    req = urllib.request.Request(API + path, data=urllib.parse.urlencode(data).encode(), headers={
        "API-Key": key, "API-Sign": sign(path, data, secret), "User-Agent": "portfolio-tracker (read-only)",
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        js = json.loads(r.read().decode())
    if js.get("error"):
        raise RuntimeError(f"{method}: {js['error']}")
    return js["result"]


def call(method, key, secret, **params):
    """private() with patient retries on Kraken's rate limit."""
    for i in range(8):
        try:
            return private(method, key, secret, **params)
        except RuntimeError as e:
            if "Rate limit" not in str(e) and "Throttled" not in str(e):
                raise
            time.sleep(15 * (i + 1))
    raise RuntimeError(f"{method}: still rate limited")


def fetch_ledgers(key, secret, start=None, end=None, budget_s=1500):
    """Entries between start and end (unix times), newest first, 50 per page. Stops early if over budget."""
    out, ofs, t0 = {}, 0, time.time()
    while True:
        params = {"ofs": ofs}
        if start:
            params["start"] = int(start)
        if end:
            params["end"] = int(end) + 1
        res = call("Ledgers", key, secret, **params)
        page = res.get("ledger", {})
        out.update(page)
        ofs += len(page)
        total = int(res.get("count", 0))
        if ofs % 1000 < 50:
            print(f"  ledger page: {ofs}/{total}", flush=True)
        if not page or ofs >= total:
            return out, True
        if time.time() - t0 > budget_s:
            return out, False
        time.sleep(6)  # Ledgers costs 2 points; the counter decays ~0.33/s on the starter tier


CACHE = "kraken_ledger_cache.json"


def day(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%d")


class Pricer:
    def __init__(self, hist):
        self.fx = dict(hist.get("fx", {}).get("GBPUSD", []))
        self.px = {}
        for b in ("crypto", "watch"):
            for s, rows in hist.get(b, {}).items():
                self.px.setdefault(s, dict(rows))

    @staticmethod
    def _on(series, d):
        if not series:
            return None
        if d in series:
            return series[d]
        earlier = [k for k in series if k <= d]
        return series[max(earlier)] if earlier else None

    def gbp(self, asset, qty, d):
        """GBP value of qty of asset on day d, or None if unknown."""
        if asset == "GBP":
            return qty
        if asset in ("USD", "USDC", "USDT", "USDG"):
            r = self._on(self.fx, d)
            return qty / r if r else None
        if asset == "EUR":
            return qty * 0.85  # rough; EUR legs are rare here
        p = self._on(self.px.get(asset, {}), d)
        return qty * p if p else None


def compute(ledger, balances, pricer):
    pool = defaultdict(lambda: {"qty": 0.0, "cost_gbp": 0.0, "realised_gbp": 0.0, "fees_gbp": 0.0, "rewards_qty": 0.0, "bought_gbp": 0.0, "sold_gbp": 0.0})
    flows = {"deposits_gbp": 0.0, "withdrawals_gbp": 0.0, "crypto_in_gbp": 0.0, "crypto_out_gbp": 0.0, "fees_gbp": 0.0, "rewards_gbp": 0.0}
    warn = []
    groups = defaultdict(list)
    for lid, e in ledger.items():
        e = dict(e, id=lid, a=norm(e["asset"]), amt=float(e["amount"]), fee=float(e.get("fee", 0) or 0))
        groups[e["refid"]].append(e)

    def unknown(what):
        if len(warn) < 30:
            warn.append(what)

    def add(a, q, cost):
        pool[a]["qty"] += q
        pool[a]["cost_gbp"] += cost

    def remove(a, q, proceeds):
        p = pool[a]
        q = min(q, p["qty"]) if p["qty"] > 0 else 0
        avg = p["cost_gbp"] / p["qty"] if p["qty"] > 1e-12 else 0
        if proceeds is not None and q:
            p["realised_gbp"] += proceeds - avg * q
        p["cost_gbp"] -= avg * q
        p["qty"] -= q

    for ref, es in sorted(groups.items(), key=lambda kv: min(float(x["time"]) for x in kv[1])):
        d = day(min(float(x["time"]) for x in es))
        types = {x["type"] for x in es}
        for x in es:  # fees, valued in GBP
            if x["fee"]:
                g = pricer.gbp(x["a"], x["fee"], d)
                if g is not None:
                    flows["fees_gbp"] += g
                    if x["a"] not in FIAT:
                        pool[x["a"]]["fees_gbp"] += g
        if types & {"trade", "spend", "receive"}:
            legs = defaultdict(float)
            for x in es:
                legs[x["a"]] += x["amt"] - x["fee"]
            crypto = {a: v for a, v in legs.items() if a not in FIAT and abs(v) > 1e-12}
            fiat = {a: v for a, v in legs.items() if a in FIAT and abs(v) > 1e-12}
            fiat_gbp = sum((pricer.gbp(a, -v, d) or 0) for a, v in fiat.items())  # >0 = fiat spent
            if len(crypto) == 1 and fiat:
                (a, q), = crypto.items()
                if q > 0:  # buy: cost includes the fiat fee
                    add(a, q, fiat_gbp)
                    pool[a]["bought_gbp"] += fiat_gbp
                else:  # sell
                    remove(a, -q, -fiat_gbp)
                    pool[a]["sold_gbp"] += -fiat_gbp
            elif len(crypto) == 2 and not fiat:
                (a1, q1), (a2, q2) = crypto.items()
                (ga, gq), (sa, sq) = ((a1, q1), (a2, -q2)) if q1 > 0 else ((a2, q2), (a1, -q1))
                val = pricer.gbp(ga, gq, d)
                if val is None:
                    val = pricer.gbp(sa, sq, d)
                if val is None:
                    unknown(f"{d}: no GBP price for {sa}->{ga} trade; cost carried over")
                    p = pool[sa]
                    val = (p["cost_gbp"] / p["qty"] * sq) if p["qty"] > 1e-12 else 0
                remove(sa, sq, val)
                add(ga, gq, val)
            elif crypto:
                unknown(f"{d}: unusual trade {ref} with {sorted(legs)}")
                for a, q in crypto.items():
                    add(a, q, 0) if q > 0 else remove(a, -q, None)
            continue
        moved = defaultdict(float)
        for x in es:
            a, net = x["a"], x["amt"] - x["fee"]
            t = x["type"]
            if t in ("deposit", "withdrawal"):
                if a in FIAT:
                    g = pricer.gbp(a, abs(x["amt"]), d) or 0
                    flows["deposits_gbp" if x["amt"] > 0 else "withdrawals_gbp"] += g
                else:
                    g = pricer.gbp(a, abs(net), d)
                    if g is None:
                        unknown(f"{d}: no GBP price for {a} {t}; treated as zero cost")
                        g = 0
                    if net > 0:
                        flows["crypto_in_gbp"] += g
                        add(a, net, g)
                    else:
                        flows["crypto_out_gbp"] += g
                        remove(a, -net, None)
            elif t in ("staking", "earn", "dividend", "reward", "airdrop") and x["amt"] > 0 and a not in FIAT:
                g = pricer.gbp(a, net, d) or 0
                flows["rewards_gbp"] += g
                pool[a]["rewards_qty"] += net
                add(a, net, g)  # rewards are income at market value, which becomes their cost
            elif t in ("transfer", "staking", "earn", "margin", "rollover", "settled", "adjustment", "credit", "sale", "conversion", "nfttrade", "custodytransfer"):
                # internal moves (spot <-> staking) net to zero once both legs are summed
                if a not in FIAT:
                    moved[a] += net
            else:
                unknown(f"{d}: unhandled ledger type {t} for {a}")
        for a, q in moved.items():
            if q > 1e-12:
                add(a, q, 0)
            elif q < -1e-12:
                remove(a, -q, None)

    bal = defaultdict(float)
    for k, v in balances.items():
        bal[norm(k)] += float(v)
    assets = {}
    for a, q in bal.items():
        if a in FIAT or q <= 1e-10:
            continue
        p = pool.get(a, {"cost_gbp": 0.0, "qty": 0.0})
        # scale the pool to the real balance so tiny rounding gaps don't distort cost
        cost = p["cost_gbp"] * (q / p["qty"]) if p.get("qty", 0) > 1e-12 else 0.0
        assets[a] = {"qty": q, "cost_gbp": round(cost, 2), **{k: round(pool[a][k], 2) for k in ("realised_gbp", "fees_gbp", "bought_gbp", "sold_gbp")}, "rewards_qty": pool[a]["rewards_qty"]}
    closed = {a: round(p["realised_gbp"], 2) for a, p in pool.items() if a not in assets and a not in FIAT and abs(p["realised_gbp"]) >= 0.01}
    times = [float(e["time"]) for e in ledger.values()]
    return {
        "as_of": now_iso(), "source": "Kraken API (read-only)", "entries": len(ledger),
        "first": datetime.fromtimestamp(min(times), timezone.utc).strftime("%Y-%m-%d") if times else None,
        "cash": {c: round(bal.get(c, 0.0), 2) for c in FIAT if abs(bal.get(c, 0.0)) >= 0.005},
        "assets": assets, "closed_realised_gbp": closed,
        "realised_gbp": round(sum(p["realised_gbp"] for p in pool.values()), 2),
        **{k: round(v, 2) for k, v in flows.items()},
        "net_deposited_gbp": round(flows["deposits_gbp"] - flows["withdrawals_gbp"], 2),
        "warnings": warn,
    }


def main():
    key, secret, pw = (os.environ.get(k, "").strip() for k in ("KRAKEN_API_KEY", "KRAKEN_API_SECRET", "PORTFOLIO_PASSPHRASE"))
    if not (key and secret and pw):
        print("Kraken sync skipped: secrets not set")
        return
    from seal_holdings import seal, unseal
    cache, done = {}, True
    vault = load(CACHE)
    if vault:
        try:
            c = json.loads(unseal(vault, pw))
            cache, done = c.get("ledger", {}), c.get("complete", True)
        except Exception as e:  # noqa: BLE001
            print(f"cache unreadable, starting over: {type(e).__name__}")
    try:
        balances = call("Balance", key, secret)
        if cache and done:  # normal hourly run: only the last two days
            newest = max(float(e["time"]) for e in cache.values())
            new, ok = fetch_ledgers(key, secret, start=newest - 2 * 86400)
        else:  # first run, or resuming one that ran out of time: keep paging back from the oldest entry so far
            oldest = min((float(e["time"]) for e in cache.values()), default=None)
            new, done = fetch_ledgers(key, secret, end=oldest)
        cache.update(new)
    except Exception as e:  # noqa: BLE001
        print(f"Kraken sync failed: {e}")  # never print keys or balances
        return
    save(CACHE, seal(json.dumps({"ledger": cache, "complete": done}, separators=(",", ":")).encode(), pw))
    if not done:
        print(f"Kraken history not complete yet ({len(cache)} entries so far); the next run continues")
        return
    ledger = cache
    summary = compute(ledger, balances, Pricer(load("price_history.json", {}) or {}))
    save("kraken_vault.json", seal(json.dumps(summary, separators=(",", ":")).encode(), pw))
    print(f"Kraken sync ok: {summary['entries']} ledger entries, {len(summary['assets'])} assets, {len(summary['warnings'])} warnings")


if __name__ == "__main__":
    main()
