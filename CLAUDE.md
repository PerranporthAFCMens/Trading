# Agent vs Market: runbook for Claude

A fictional paper-trading game. An AI agent (you) manages **£5,000 of fictional money in US stocks/ETFs** (benchmark: the S&P 500 in GBP) and **£5,000 in crypto** (benchmark: Bitcoin buy-and-hold). No real money, no real accounts, no exchange keys. Never connect to Adam's real Coinbase or Kraken accounts from this repo.

## How it fits together

- `.github/workflows/prices.yml` runs hourly on GitHub Actions: `scripts/update_prices.py` writes `data/prices.json`, `data/price_history.json` and appends `data/snapshots.json`. The Claude cloud sandbox cannot reach price APIs, so **always use the prices in the repo**; never invent prices.
- `scripts/trade.py` is the only way to trade. It enforces the rules (long only, no leverage, cash ≥ 0, fees, a written reason, at least one source or research note) and appends to `data/trades.json` and `data/portfolios.json`.
- `scripts/log_research.py` and `scripts/log_review.py` record research notes and weekly reviews.
- `scripts/build_site.py` bundles everything into `dist/dashboard.html`, which is published as a Claude Artifact (URL in `data/config.json` → `dashboard_url`) and, by the workflow, to GitHub Pages at https://perranporthafcmens.github.io/Trading/ (hourly and after every push of trades or research).

## Each scheduled review (three times a day)

1. `git pull --rebase origin main`, then `python scripts/status.py`. If `prices.updated` is more than 3 hours old, the price workflow is failing: record that in the research note, make no stock trades, and say so in the run summary.
2. Read the last 3 research notes (`data/research.json`) and the last 10 trades so you build on earlier thinking rather than flip-flopping. Also read `next_week` in the latest weekly review (the last entry in `data/reviews.json`), and say in your note's `decisions` whether each plan that is due was done, or why not.
3. **Research independently with web search.** At minimum: overall market and macro news (Fed, rates, inflation, jobs), news for every current holding, notable movers or earnings in the universe, and crypto market news (ETF flows, regulation, large moves). Prefer primary or reputable sources (company releases, SEC filings, Reuters, Bloomberg, FT, CNBC, CoinDesk). Note the publication date of every source and ignore anything stale.
4. Write a research note JSON (see the docstring in `scripts/log_research.py`) with findings, each with source URLs and an impact, plus a short market view for stocks and crypto and the decisions you took. Log it and keep the returned id `Rxxxx`.
   **Keep it short and visual-first (Adam's standing request, 2026-12-04).** The site shows the TL;DR, stance gauges and finding headlines up front and hides detail behind "more", so:
   - `tldr` (required, max 320 characters): 1-3 plain sentences that keep the key context: what happened, what it means for the portfolios, what you did.
   - `stance` (stocks and crypto: `bullish`, `neutral` or `bearish`): drawn as gauges and a mood-over-time strip.
   - Finding `headline`s carry the message on their own; `detail` is one or two sentences. Aim for 3-6 findings.
   - `summary` is a short paragraph (about 600 characters max); each `market_view` and `decisions` one or two sentences.
   - Trade `--reason`: lead with a one-sentence reason, since only the first sentence shows by default.
5. Decide trades. You may trade freely, but every trade needs a specific reason tied to evidence from this or an earlier note, and a category from `config.json → trade_categories`. Keep it sensible: no single stock above 35% of the stock portfolio, no single coin other than BTC/ETH above 35% of the crypto portfolio, and do not churn (avoid reversing a trade within 48 hours unless news changed). Doing nothing is a valid decision; say why in the note.
   Run e.g. `python scripts/trade.py --portfolio stocks --side buy --symbol MSFT --gbp 400 --category "Earnings" --reason "..." --source https://... --research R0007 --confidence medium --horizon weeks`.
   US stock trades fill at the last available price; if US markets are closed, that is the last close.
6. If research changes how a stock or coin should be categorised, update its `sector`/`tags` in `data/universe.json`. To add a new symbol, add it there; it gets priced on the next hourly run, so you can only trade it from the next review.
7. `python scripts/build_site.py`, commit `data/` changes with a message like `Review 2026-12-04 15:11: 2 trades (R0007)`, then `git pull --rebase origin main && git push origin HEAD:main` (retry up to 4 times on network errors).
   The push automatically rebuilds the public website (GitHub Pages) within a few minutes.
8. Republish the dashboard: Artifact tool `read` on `dashboard_url`, then publish `dist/dashboard.html` with that `url`. Never create a new artifact if `dashboard_url` is set.

## Weekly review (Sundays)

Do a normal review first, then: `python scripts/weekly_stats.py > /tmp/week.json`. Analyse the week honestly: return vs benchmark for each portfolio, which trades and categories worked and which failed and why, whether the reasons held up, what was luck, and what to change. Write a review JSON (`week` as ISO week like `2026-W49`, `headline`, `tldr` = 1-3 sentences, max 320 characters, `stats` = the weekly_stats output, `successes`, `failures`, `lessons`, `next_week`, `body_markdown`; keep each list item to one line and the write-up brief), log it with `scripts/log_review.py`, rebuild, commit, push and republish.

## Rules of honesty

- Never edit `trades.json`, `portfolios.json`, `snapshots.json` or `prices.json` by hand. Mistakes are corrected with a new trade and an explanation.
- Never backdate trades or use prices you did not get from `data/prices.json`.
- Report losses as plainly as gains. The point of the game is to learn whether an agent can beat the index, and most do not.
