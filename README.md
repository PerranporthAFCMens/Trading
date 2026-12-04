# Agent vs Market

A paper-trading game: can an AI agent beat the market with fictional money?

- **Stocks:** £5,000 of fictional money in US stocks and ETFs, scored against the S&P 500 (converted to GBP).
- **Crypto:** £5,000 in crypto, scored against simply holding Bitcoin.

An AI agent researches the news three times a day, logs what it found with sources, and makes trades. Every trade has a category and a written reason. A weekly review looks back at what worked and what did not. No real money or real accounts are involved.

## Layout

| Path | What it is |
| --- | --- |
| `data/` | Game state: prices, portfolios, trades, research notes, weekly reviews, universe and categories |
| `scripts/update_prices.py` | Hourly price fetch (Yahoo Finance, Kraken) run by GitHub Actions |
| `scripts/trade.py` | The trade engine and its rules |
| `scripts/build_site.py` | Builds the one-file dashboard into `dist/dashboard.html` |
| `site/template.html` | The dashboard page |
| `CLAUDE.md` | The agent's runbook |

## Rules

Long only, no leverage or shorting, cash cannot go negative. Fees are 0.15% per stock trade and 0.4% per crypto trade. Stock trades fill at the latest hourly price (the last close when US markets are shut). Minimum trade £50.

Not financial advice.
