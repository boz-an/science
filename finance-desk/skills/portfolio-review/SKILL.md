---
name: portfolio-review
description: Live review of a stock portfolio from a list of holdings, in any currency. Current value, weights, day change, unrealized P&L, volatility, beta, 1-day 95% Value-at-Risk and expected shortfall, 1-year return and max drawdown against a benchmark, each position's share of total risk, highly correlated pairs, and concrete suggestions (concentration trims, rebalance-to-target trades, loss reviews). Converts pence, euros and other currencies into one base currency. Use this whenever the user shares holdings, a brokerage export or a list of positions, or asks to review, check, rebalance or de-risk a portfolio.
---

# Portfolio review

## Input

A CSV with at least `symbol,shares`. Optional columns: `cost_basis` (per
share) and `target_weight` (percent). Example (`holdings.example.csv` in
this skill's folder):

```csv
symbol,shares,cost_basis,target_weight
AAPL,40,190.00,20
VTI,60,280.00,25
CASH,5000,,5
```

- Symbols are Yahoo Finance symbols: non-US listings need an exchange suffix
  (`SAP.DE`, `VOD.L`, `OMV.VI`).
- `CASH` is a cash balance in the base currency, with the amount in
  `shares`. Cash in another currency is `CASH-EUR`, `CASH-USD` and so on.
- `cost_basis` is per share in the stock's own trading currency, in major
  units: pounds for London stocks, not pence.
- A symbol on several rows (purchase lots) is merged: shares add up and the
  cost basis becomes the share-weighted average. Rows with 0 shares are
  skipped. Short positions aren't supported.
- Commas, semicolons or tabs all work as separators, and numbers like
  `$1,234.50` or `1.234,50` are read correctly.
- If the user pastes holdings in chat, write them to a CSV in a scratch or
  working directory first. Never upload them anywhere.

## Running the engine

The engine is `fin.py` in this skill's folder (the folder this file is in).
It needs only Python 3, with nothing to install:

```bash
FIN="/path/to/this/skill/fin.py"
python3 "$FIN" portfolio holdings.csv
python3 "$FIN" portfolio holdings.csv --base EUR --benchmark ^STOXX50E
python3 "$FIN" portfolio holdings.csv --benchmark QQQ --max-weight 15 --json
```

`--base` is the currency everything is reported in (default USD). Ask the
user, or pick their home currency if it's clear (EUR for a European
investor). Prices are converted at live exchange rates, and returns,
volatility and VaR are measured in the base currency.

**If a command prints `NETWORK BLOCKED`**, this sandbox can't reach the data
sources. Don't answer from memory. Tell the user that code execution needs
network access to `query1.finance.yahoo.com` (prices and exchange rates). In
Claude they can allow it under Settings > Capabilities, in the code
execution network settings; on Team and Enterprise plans an owner sets this
in the organization settings.

## Reading the output

- `riskC` is each position's share of total portfolio variance. A position
  whose risk share is much bigger than its weight drives the outcome.
- **VaR 95% (1 day)** is the loss exceeded on about 1 day in 20, judging by
  the last year of returns. **Expected shortfall** is the average loss on
  those bad days.
- Beta above 1.3 means the portfolio amplifies market moves.
- Correlation of 0.85 or more between two holdings means they offer little
  diversification.
- **P&L with foreign stocks** is measured in each stock's own currency, so
  it leaves out currency gains and losses since purchase. Say so when the
  portfolio mixes currencies.
- Repeat every line under `WARNINGS`, such as a cost basis that looks like
  it was entered in pence.

## Suggestions

The engine prints rule-based suggestions. Present them, then add judgment:

- Sort them by impact: concentration and risk drivers first, small
  rebalance trades last.
- For trims and sells in taxable accounts, mention tax lots and holding
  periods. Ask before assuming the account type.
- In a RISK-OFF market regime (the market-pulse skill's `regime`),
  de-risking suggestions deserve more weight.
- For any single name flagged, offer a stock checkup.

This pack only reads data. It never places orders. Present trades as a
list the user can act on in their own broker. End with: rule-based
analysis, not financial advice.
