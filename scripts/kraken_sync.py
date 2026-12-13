"""Read Adam's real Kraken account (read-only API key) and seal a P&L summary into data/kraken_vault.json.

Runs in GitHub Actions only (the Claude sandbox cannot reach Kraken). Needs secrets
KRAKEN_API_KEY, KRAKEN_API_SECRET and PORTFOLIO_PASSPHRASE; does nothing if any is missing.
Calls only Balance, Ledgers and the ledger export endpoints: no trading, no withdrawals.
Nothing in plaintext is written to the repo.

The account has a very long ledger (~250k entries), so history comes in two steps:
1. First run: ask Kraken for a full ledger export (AddExport, needs the "Export data"
   permission), and on later runs download it once it is ready and replay it.
2. After that: each run fetches only entries since the last one (Ledgers with start=).
The running tally (average-cost pools per asset, money in and out) is kept, sealed,
in data/kraken_state.json, which stays small whatever the history length.

Cost basis is an average-cost pool per asset (close to HMRC's section 104 pooling, but
ignoring the same-day and 30-day rules), in GBP. USD legs convert at that day's GBP/USD;
crypto-to-crypto trades, crypto deposits and rewards use that day's GBP close from
price_history.json (about a year deep; older ones are flagged).
"""
import base64
import bisect
import csv
import hashlib
import hmac
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import zipfile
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


def private(method, key, secret, raw=False, **params):
    path = f"/0/private/{method}"
    data = {"nonce": str(time.time_ns() // 1000), **params}
    req = urllib.request.Request(API + path, data=urllib.parse.urlencode(data).encode(), headers={
        "API-Key": key, "API-Sign": sign(path, data, secret), "User-Agent": "portfolio-tracker (read-only)",
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
    if raw and body[:2] == b"PK":
        return body
    js = json.loads(body.decode())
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


def fetch_since(key, secret, start, budget_s=1500):
    """Ledger entries newer than start (unix time), 50 per page. Returns (entries, finished)."""
    out, ofs, t0 = {}, 0, time.time()
    while True:
        res = call("Ledgers", key, secret, ofs=ofs, start=int(start))
        page = res.get("ledger", {})
        out.update(page)
        ofs += len(page)
        if not page or ofs >= int(res.get("count", 0)):
            return out, True
        if time.time() - t0 > budget_s:
            return out, False
        time.sleep(6)  # Ledgers costs 2 points; the counter decays ~0.33/s on the starter tier


def parse_export(zbytes):
    """Kraken ledger export zip -> {ledger_id: entry} in the same shape the Ledgers call returns."""
    z = zipfile.ZipFile(io.BytesIO(zbytes))
    name = next(n for n in z.namelist() if n.lower().endswith((".csv", ".tsv")))
    text = z.read(name).decode("utf-8-sig")
    rows = csv.DictReader(io.StringIO(text), delimiter="\t" if name.lower().endswith(".tsv") else ",")
    out = {}
    for r in rows:
        t = r.get("time", "")
        try:
            ts = float(t)
        except ValueError:
            ts = datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        out[r.get("txid") or r.get("id")] = {"refid": r.get("refid", ""), "time": ts, "type": r.get("type", ""),
            "subtype": r.get("subtype", ""), "asset": r.get("asset", ""), "amount": r.get("amount", "0") or "0", "fee": r.get("fee", "0") or "0"}
    return out


def day(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%d")


class Pricer:
    _keys = {}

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
        keys = Pricer._keys.get(id(series))
        if keys is None:
            keys = Pricer._keys[id(series)] = sorted(series)
        i = bisect.bisect_right(keys, d)
        return series[keys[i - 1]] if i else None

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


class Tally:
    """Average-cost pools per asset plus money in and out, built by replaying ledger entries in time order."""

    POOL = ("qty", "cost_gbp", "realised_gbp", "fees_gbp", "rewards_qty", "bought_gbp", "sold_gbp")
    FLOWS = ("deposits_gbp", "withdrawals_gbp", "crypto_in_gbp", "crypto_out_gbp", "fees_gbp", "rewards_gbp", "margin_pnl_gbp")

    def __init__(self, st=None):
        st = st or {}
        self.pool = defaultdict(lambda: dict.fromkeys(self.POOL, 0.0))
        for a, p in st.get("pool", {}).items():
            self.pool[a].update(p)
        self.flows = {k: st.get("flows", {}).get(k, 0.0) for k in self.FLOWS}
        self.warn = st.get("warn", [])
        self.unpriced = st.get("unpriced", 0)
        self.last = st.get("last", 0.0)
        self.first = st.get("first")
        self.n = st.get("n", 0)
        self.recent = set(st.get("recent", []))
        self.diag = st.get("diag", {})

    def state(self):
        cut = self.last - 3 * 86400
        return {"pool": {a: p for a, p in self.pool.items() if any(abs(v) > 1e-12 for v in p.values())}, "flows": self.flows,
                "diag": self.diag, "warn": self.warn[-30:], "unpriced": self.unpriced, "last": self.last, "first": self.first, "n": self.n,
                "recent": sorted(i for i, t in self._recent_t.items() if t >= cut) if hasattr(self, "_recent_t") else sorted(self.recent)}

    def note(self, what):
        if len(self.warn) < 30:
            self.warn.append(what)

    def add(self, a, q, cost):
        self.pool[a]["qty"] += q
        self.pool[a]["cost_gbp"] += cost

    def remove(self, a, q, proceeds):
        p = self.pool[a]
        q = min(q, p["qty"]) if p["qty"] > 0 else 0
        avg = p["cost_gbp"] / p["qty"] if p["qty"] > 1e-12 else 0
        if proceeds is not None and q:
            p["realised_gbp"] += proceeds - avg * q
        p["cost_gbp"] -= avg * q
        p["qty"] -= q

    def replay(self, ledger, pricer):
        """Apply entries not seen before, oldest first."""
        self._recent_t = getattr(self, "_recent_t", {i: self.last for i in self.recent})
        groups = defaultdict(list)
        for lid, e in ledger.items():
            if lid in self._recent_t:
                continue
            groups[e["refid"] or lid].append(dict(e, id=lid, a=norm(e["asset"]), amt=float(e["amount"]), fee=float(e.get("fee", 0) or 0), t=float(e["time"])))
        for es in groups.values():  # aggregate shape of the history (no single entries), to check the rules below
            for x in es:
                k = f'{x["type"]}|{x.get("subtype", "")}|{x["a"]}'
                g = self.diag.setdefault(k, [0, 0.0, x["t"], x["t"]])
                g[0] += 1
                g[1] += x["amt"]
                g[2], g[3] = min(g[2], x["t"]), max(g[3], x["t"])
        for ref, es in sorted(groups.items(), key=lambda kv: min(x["t"] for x in kv[1])):
            t = min(x["t"] for x in es)
            self.apply(ref, es, day(t), pricer)
            for x in es:
                self._recent_t[x["id"]] = x["t"]
            self.n += len(es)
            self.last = max(self.last, max(x["t"] for x in es))
            self.first = min(self.first or t, t)

    def gbp(self, pricer, a, q, d):
        g = pricer.gbp(a, q, d)
        if g is None:
            self.unpriced += 1
        return g

    def apply(self, ref, es, d, pricer):
        P, F = self.pool, self.flows
        types = {x["type"] for x in es}
        for x in es:
            if x["fee"]:
                g = pricer.gbp(x["a"], x["fee"], d)
                if g is not None:
                    F["fees_gbp"] += g
                    if x["a"] not in FIAT:
                        P[x["a"]]["fees_gbp"] += g
        if types & {"trade", "spend", "receive"}:
            legs = defaultdict(float)
            for x in es:
                legs[x["a"]] += x["amt"] - x["fee"]
            crypto = {a: v for a, v in legs.items() if a not in FIAT and abs(v) > 1e-12}
            fiat = {a: v for a, v in legs.items() if a in FIAT and abs(v) > 1e-12}
            fiat_gbp = sum((pricer.gbp(a, -v, d) or 0) for a, v in fiat.items())  # >0 = fiat spent
            if len(crypto) == 1 and fiat:
                (a, q), = crypto.items()
                if q > 0:
                    self.add(a, q, fiat_gbp)
                    P[a]["bought_gbp"] += fiat_gbp
                else:
                    self.remove(a, -q, -fiat_gbp)
                    P[a]["sold_gbp"] += -fiat_gbp
            elif len(crypto) == 2 and not fiat:
                (a1, q1), (a2, q2) = crypto.items()
                (ga, gq), (sa, sq) = ((a1, q1), (a2, -q2)) if q1 > 0 else ((a2, q2), (a1, -q1))
                val = pricer.gbp(ga, gq, d)
                if val is None:
                    val = pricer.gbp(sa, sq, d)
                if val is None:
                    self.unpriced += 1
                    p = P[sa]
                    val = (p["cost_gbp"] / p["qty"] * sq) if p["qty"] > 1e-12 else 0
                self.remove(sa, sq, val)
                self.add(ga, gq, val)
            elif crypto:
                self.note(f"{d}: unusual trade with {sorted(legs)}")
                for a, q in crypto.items():
                    self.add(a, q, 0) if q > 0 else self.remove(a, -q, None)
            return
        moved = defaultdict(float)
        for x in es:
            a, net, t = x["a"], x["amt"] - x["fee"], x["type"]
            if t in ("deposit", "withdrawal"):
                if a in FIAT:
                    g = pricer.gbp(a, abs(x["amt"]), d) or 0
                    F["deposits_gbp" if x["amt"] > 0 else "withdrawals_gbp"] += g
                else:
                    g = self.gbp(pricer, a, abs(net), d) or 0
                    if net > 0:
                        F["crypto_in_gbp"] += g
                        self.add(a, net, g)
                    else:
                        F["crypto_out_gbp"] += g
                        self.remove(a, -net, None)
            elif t == "margin":
                # a margin position's profit or loss, settled in this asset (2023-24 history)
                g = self.gbp(pricer, a, abs(x["amt"]), d) or 0
                F["margin_pnl_gbp"] += g if x["amt"] > 0 else -g
                if a not in FIAT and x["amt"]:
                    if x["amt"] > 0:
                        self.add(a, x["amt"], g)  # a profit paid in coins: those coins cost their market value
                    else:
                        self.remove(a, -x["amt"], g)  # paying a loss in coins also disposes of them at market value
                if a not in FIAT and x["fee"]:
                    self.remove(a, x["fee"], None)
            elif x["amt"] > 0 and a not in FIAT and (x.get("subtype") == "reward" or t in ("staking", "dividend", "airdrop", "reward")) and x.get("subtype", "") not in ("allocation", "deallocation", "autoallocation", "migration", "spottostaking", "stakingfromspot", "spotfromstaking", "stakingtospot"):
                g = self.gbp(pricer, a, net, d) or 0
                F["rewards_gbp"] += g
                P[a]["rewards_qty"] += net
                self.add(a, net, g)
            elif t in ("transfer", "staking", "earn", "rollover", "settled", "adjustment", "credit", "sale", "conversion", "nfttrade", "custodytransfer", "invite bonus"):
                if a not in FIAT:
                    moved[a] += net
            else:
                self.note(f"{d}: unhandled ledger type {t} for {a}")
        for a, q in moved.items():
            if q > 1e-12:
                self.add(a, q, 0)
            elif q < -1e-12:
                self.remove(a, -q, None)

    def summary(self, balances):
        bal = defaultdict(float)
        for k, v in balances.items():
            bal[norm(k)] += float(v)
        assets = {}
        for a, q in bal.items():
            if a in FIAT or q <= 1e-10:
                continue
            p = self.pool.get(a, dict.fromkeys(self.POOL, 0.0))
            cost = p["cost_gbp"] * (q / p["qty"]) if p["qty"] > 1e-12 else 0.0
            assets[a] = {"qty": q, "cost_gbp": round(cost, 2), **{k: round(p[k], 2) for k in ("realised_gbp", "fees_gbp", "bought_gbp", "sold_gbp")}, "rewards_qty": p["rewards_qty"]}
        closed = {a: round(p["realised_gbp"], 2) for a, p in self.pool.items() if a not in assets and a not in FIAT and abs(p["realised_gbp"]) >= 0.01}
        warn = list(self.warn)
        if self.unpriced:
            warn.append(f"{self.unpriced} entries had no GBP price for their day (mostly older than a year) and were valued at zero")
        return {"as_of": now_iso(), "source": "Kraken API (read-only)", "entries": self.n,
                "first": datetime.fromtimestamp(self.first, timezone.utc).strftime("%Y-%m-%d") if self.first else None,
                "cash": {c: round(bal.get(c, 0.0), 2) for c in FIAT if abs(bal.get(c, 0.0)) >= 0.005},
                "assets": assets, "closed_realised_gbp": closed,
                "realised_gbp": round(sum(p["realised_gbp"] for p in self.pool.values()) + self.flows["margin_pnl_gbp"], 2),
                "spot_realised_gbp": round(sum(p["realised_gbp"] for p in self.pool.values()), 2),
                **{k: round(v, 2) for k, v in self.flows.items()},
                "net_deposited_gbp": round(self.flows["deposits_gbp"] - self.flows["withdrawals_gbp"], 2), "warnings": warn}


STATE = "kraken_state.json"
VERSION = 3  # bump to rebuild the tally from a fresh export after changing the rules


def longer_history(pricer, assets):
    """Kraken history goes back years; price_history.json only ~1 year. Fill older GBP closes from Yahoo."""
    from update_prices import yahoo_chart
    for a in sorted(assets):
        if a in FIAT or a in ("USDC", "USDT", "USDG", "DAI") or len(pricer.px.get(a, {})) > 500:
            continue
        try:
            series = yahoo_chart(f"{a}-GBP", "max")["series"]
        except Exception:  # noqa: BLE001
            continue
        merged = dict(series)
        merged.update(pricer.px.get(a, {}))
        pricer.px[a] = merged
        Pricer._keys.pop(id(merged), None)
        time.sleep(0.5)


def main():
    key, secret, pw = (os.environ.get(k, "").strip() for k in ("KRAKEN_API_KEY", "KRAKEN_API_SECRET", "PORTFOLIO_PASSPHRASE"))
    if not (key and secret and pw):
        print("Kraken sync skipped: secrets not set")
        return
    from seal_holdings import seal, unseal
    st = {}
    if load(STATE):
        try:
            st = json.loads(unseal(load(STATE), pw))
        except Exception as e:  # noqa: BLE001
            print(f"state unreadable, starting over: {type(e).__name__}")
    pricer = Pricer(load("price_history.json", {}) or {})

    def keep(**extra):
        save(STATE, seal(json.dumps({**st, **extra}, separators=(",", ":")).encode(), pw))

    try:
        if st.get("built") and st.get("v") != VERSION:
            st = {}  # the rules changed: rebuild from a fresh export
        if not st.get("built"):
            exp = st.get("export_id")
            if not exp:
                res = call("AddExport", key, secret, report="ledgers", description="portfolio tracker full history", format="CSV", starttm=1262304000, endtm=int(time.time()))
                st["export_id"], st["export_end"] = res["id"], int(time.time())
                keep()
                print("Kraken: full ledger export requested; it is downloaded on a later run")
                return
            status = {r["id"]: r for r in call("ExportStatus", key, secret, report="ledgers")}.get(exp, {})
            if status.get("status") != "Processed":
                print(f"Kraken: export {status.get('status', 'not found')}; waiting")
                if not status:
                    st.pop("export_id", None)
                    keep()
                return
            ledger = parse_export(private("RetrieveExport", key, secret, raw=True, id=exp))
            longer_history(pricer, {norm(e["asset"]) for e in ledger.values()})
            fx = pricer.fx
            if len(fx) < 500:
                try:
                    from update_prices import yahoo_chart
                    older = dict(yahoo_chart("GBPUSD=X", "max")["series"])
                    older.update(fx)
                    pricer.fx = older
                except Exception:  # noqa: BLE001
                    pass
            tally = Tally()
            tally.replay(ledger, pricer)
            print(f"Kraken: replayed {tally.n} entries from the export")
            try:
                call("RemoveExport", key, secret, id=exp, type="delete")
            except Exception:  # noqa: BLE001
                pass
            st = {"built": True, "v": VERSION}
        else:
            tally = Tally(st.get("tally"))
        new, _ = fetch_since(key, secret, start=max(tally.last - 2 * 86400, 0))
        tally.replay(new, pricer)
        balances = call("Balance", key, secret)
    except Exception as e:  # noqa: BLE001
        print(f"Kraken sync failed: {e}")  # never print keys or balances
        return
    st["tally"] = tally.state()
    keep()
    summary = tally.summary(balances)
    save("kraken_vault.json", seal(json.dumps(summary, separators=(",", ":")).encode(), pw))
    print(f"Kraken sync ok: {summary['entries']} entries, {len(summary['assets'])} assets, {len(summary['warnings'])} warnings")


if __name__ == "__main__":
    main()
