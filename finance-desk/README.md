# finance-desk

Claude skills for live market checks, suggestions and estimates, built on a
small, auditable engine:

- **Python standard library only.** There's nothing to `pip install`.
- **Public data without keys** by default: Yahoo Finance chart API, SEC
  EDGAR filings, FRED rates.
- **Read-only.** There is no code that can place an order.
- **Fail-closed.** Missing data produces an error, never a guess.

It combines the best ideas from four open-source skill packs after a
security and quality review. See [AUDIT.md](AUDIT.md).

## Skills

| Skill | Ask Claude things like | Engine commands |
|---|---|---|
| `market-pulse` | "What's NVDA trading at?", "Is the market risk-off?", "Any news on AAPL?" | `quote`, `regime`, `news` |
| `stock-checkup` | "Should I buy MSFT?", "Check TSLA for me" | `check`, `tech`, `fundamentals` |
| `valuation-estimate` | "What is AAPL worth?", "What growth is priced in?" | `value`, `fundamentals`, `estimates` |
| `portfolio-review` | "Review my portfolio", "How risky are my holdings?", "Rebalance to targets" | `portfolio` |
| `trade-planner` | "How many shares if I risk 1%?", "Odds AAPL hits 375 before 325?" | `size`, `odds` |
| `options-lab` | "Price this call", "What IV is this premium?", "Payoff of my spread?" | `option`, `payoff` |

## What it checks and estimates

- **Real-time checks:**
  - Price, change, day and 52-week range, and relative volume, with a
    freshness label (real-time, delayed ~N min, or last close).
  - Optional exchange-level real-time trades with free Alpaca keys.
- **Technicals:**
  - SMA 20/50/200, RSI, MACD, ATR, Bollinger bands.
  - Returns, volatility, drawdown, and relative strength against the
    stock's local index (DAX for `.DE`, ATX for `.VI`, FTSE 100 for `.L`,
    and so on) or SPY.
  - Clustered support and resistance, and plain-English signals.
- **Fundamentals (SEC filings):**
  - Trailing-12-month revenue, earnings and free cash flow.
  - Margins, ROE, leverage, 3-year growth.
  - P/E, P/S, P/B, P/FCF, EV/EBIT, FCF yield at the live price, with
    share counts and EPS adjusted for stock splits.
  - Banks, insurers and broker-dealers are recognized from their SEC
    industry code: no FCF DCF or EV for them, P/B and ROE instead.
- **Estimates:**
  - Two-stage DCF with a live risk-free rate and a computed beta.
  - Bear/base/bull scenarios, a sensitivity grid, and a reverse DCF
    (the growth the price implies).
  - Optional analyst consensus via FMP.
- **Suggestions:** a 0-100 scorecard with a stance, entry and invalidation
  levels, portfolio trims and rebalance trades, and risk-driver flags.
- **Risk math:**
  - Fixed-fraction position sizing, using an explicit stop or ATR.
  - Monte Carlo odds of target before stop, replaying the stock's own
    bars, with gaps through a level filled at the open.
  - Portfolio VaR and expected shortfall, beta, correlations, and each
    position's share of risk, in one base currency (USD, EUR, GBP, ...)
    at live exchange rates. Pence-quoted London prices are handled.
- **Options:** Black-Scholes price, Greeks, implied vol, and multi-leg
  payoffs with breakevens.

## Install

**In Claude chat** (claude.ai, the desktop and mobile apps):

1. Get the six `.skill` files: build them with
   `python3 tools/build_skills.py` (they land in `dist/`), or save them
   from a chat that sent them. Each is self-contained: its instructions,
   the `fin.py` launcher and a copy of the engine.
2. Upload each one under **Settings > Capabilities > Skills**, or use
   **Save skill** on the file in chat. Code execution must be on.
3. Allow the data hosts in the code-execution network settings (on Team
   and Enterprise plans an owner sets this for the organization):
   `query1.finance.yahoo.com`, `feeds.finance.yahoo.com`, `www.sec.gov`,
   `data.sec.gov`, `fred.stlouisfed.org`. If they're blocked, the engine
   prints `NETWORK BLOCKED` with this list instead of failing silently,
   and the skills tell Claude not to answer from memory.
4. For fundamentals and valuations, Claude asks you which name and email
   to send to SEC EDGAR (SEC requires one) and passes it with each
   command. Nothing is stored.

**As a Claude Code plugin:**

```
/plugin marketplace add boz-an/science
/plugin install finance-desk@finance-desk
```

Moved to its own repository? Then use
`/plugin marketplace add <owner>/finance-desk`.

**As personal skills:**

```bash
git clone <this repo> && cd <repo>/finance-desk && ./install.sh
```

This copies the folder to `~/.claude/finance-desk` and symlinks each skill
into `~/.claude/skills/`. It downloads and installs nothing else.

**Configuration** (all optional, read from environment variables):

| Variable | Needed for |
|---|---|
| `SEC_USER_AGENT="Your Name you@example.com"` | fundamentals, valuation and the quality and valuation parts of `check` (SEC requires clients to identify themselves) |
| `FMP_API_KEY` | `estimates`: analyst consensus and price targets ([free tier](https://site.financialmodelingprep.com/developer/docs)) |
| `ALPACA_API_KEY_ID` + `ALPACA_API_SECRET_KEY` | real-time IEX last trade in `quote` (read-only market-data API) |
| `FINDESK_CACHE` / `FINDESK_NO_CACHE=1` | cache location (default `~/.cache/finance-desk`) or disable caching |

## Command line

The skills call this engine. You can also run it directly:

```bash
python3 fin.py quote AAPL ^GSPC BTC-USD
python3 fin.py check MSFT
python3 fin.py value AAPL --growth 0.08
python3 fin.py portfolio examples/holdings.example.csv
python3 fin.py portfolio holdings.csv --base EUR --benchmark ^STOXX50E
python3 fin.py size AAPL --account 50000 --risk 1
python3 fin.py odds AAPL --entry 342 --stop 325 --target 375 --days 15
python3 fin.py option call --symbol AAPL --strike 350 --days 30
python3 fin.py payoff "long call 100 5" "short call 110 2"
python3 fin.py regime
```

Every command accepts `--json` and `--no-cache`.

## Tests

```bash
python3 -m unittest discover -s tests
```

The 102 offline tests use synthetic data and stubbed network calls. They
cover: indicators, the DCF closed form, reverse-DCF round trip, put-call
parity, implied-vol round trip, payoffs with stock legs, sizing, seeded
Monte Carlo with gap fills, SEC TTM math, debt-tag families, stale data,
stock splits, bank handling, network-block detection, rate fallbacks,
portfolio currencies and CSV parsing, the skill headers, and the built
packages (each is unpacked elsewhere and its engine run).

## Changes in 0.2.0

- Works in Claude chat: self-contained `.skill` packages, valid skill
  headers, `NETWORK BLOCKED` errors listing the hosts to allow, and SEC
  identity passed per command.
- Currencies: pence and other minor units, a portfolio base currency with
  live FX, cash in any currency (`CASH-EUR`), local benchmark indexes.
- Fundamentals: debt from the latest balance sheet only, with no double
  counting of current portions and itemized debt for REITs. Stale figures
  are dropped and flagged, not used. Shares and EPS are split-adjusted
  using filing dates. Banks, insurers and broker-dealers are recognized.
  Exxon's 2026 move to a new SEC registrant is bridged with its
  predecessor's history.
- Rates: the Treasury yield matching the horizon (FRED, then Yahoo). If
  both fail, the engine stops instead of assuming a rate.
- Portfolio CSV: purchase lots merged, `$1,234.50` and `1.234,50` both
  read, semicolon files accepted, `USD` is no longer read as cash (it is
  an ETF ticker).
- Odds: gaps through the stop or target fill at the open. Options: stock
  legs counted in shares, trailing dividend yield by default.

## Limits

- Yahoo's chart API is free but unofficial. Its prices are real-time or
  near real-time for most US listings, and the output always states how
  old the price is.
- Fundamentals cover US-GAAP SEC filers. Non-US listings, foreign IFRS
  filers and ETFs get price-based analysis only. SEC's data sometimes lags
  a company's latest filings; the output warns when it does.
- A plain FCF DCF undervalues heavy reinvesters, and doesn't fit banks,
  insurers or REITs. The skills tell Claude to say so.
- Odds come from history. Earnings, news and regime shifts can break them.

**Not financial advice.** finance-desk produces rule-based analysis from
public data. Verify the numbers and consider your own situation before
acting.
