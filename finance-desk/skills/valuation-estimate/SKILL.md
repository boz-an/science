---
name: valuation-estimate
description: Fair-value estimates for US-listed companies. A two-stage DCF on SEC-reported free cash flow with a live Treasury rate and computed beta, bear, base and bull scenarios, a WACC by terminal-growth sensitivity grid, a reverse DCF showing the growth the current price implies, and multiples (P/E, P/S, P/B, P/FCF, EV/EBIT). Recognizes banks and insurers, where a cash-flow DCF does not apply. Use this whenever the user asks what a stock is worth, whether it is over- or undervalued, for intrinsic value, a price target or a DCF, or what growth the price bakes in.
---

# Valuation estimate

Estimates, not facts. Every input is shown so the user can disagree with it.

## Running the engine

The engine is `fin.py` in this skill's folder (the folder this file is in).
It needs only Python 3, with nothing to install:

```bash
FIN="/path/to/this/skill/fin.py"
python3 "$FIN" value AAPL                                  # defaults from filings and market data
python3 "$FIN" value AAPL --growth 0.10 --terminal 0.03   # the user's assumptions
python3 "$FIN" value AAPL --wacc 0.085                    # fixed discount rate
python3 "$FIN" value SNOW --fcf-margin 0.25               # value on revenue x steady-state FCF margin
python3 "$FIN" fundamentals AAPL                          # the reported numbers behind it
python3 "$FIN" estimates AAPL                             # analyst consensus (needs FMP_API_KEY)
```

**SEC identity.** SEC EDGAR requires a name and email with every request.
If a command asks for `SEC_USER_AGENT`, ask the user which name and email to
use. Never invent one. Then put it in front of every command, because shell
variables don't carry over between commands here:

```bash
SEC_USER_AGENT="Jane Doe jane@example.com" python3 "$FIN" value AAPL
```

`estimates` needs a free Financial Modeling Prep key in `FMP_API_KEY`.
Without one, say consensus estimates are unavailable and rely on the DCF.

**If a command prints `NETWORK BLOCKED`**, this sandbox can't reach the data
sources. Don't answer from memory. Tell the user that code execution needs
network access to `query1.finance.yahoo.com`, `www.sec.gov`, `data.sec.gov`
and `fred.stlouisfed.org`. In Claude they can allow these domains under
Settings > Capabilities, in the code execution network settings; on Team
and Enterprise plans an owner sets this in the organization settings.

## Model (explain briefly when presenting)

- **Starting FCF:** trailing-12-month operating cash flow minus capex from
  10-K/10-Q filings. If that isn't positive, the engine uses the 3-year
  average. If that also isn't positive, it stops and asks for
  `--fcf-margin`.
- **Growth:** 5 years at the base rate (default: 3-year revenue CAGR,
  clamped between -2% and 20%), then a linear fade to terminal growth by
  year 10.
- **Discount rate:** CAPM cost of equity, with the live 10-year Treasury
  yield (FRED, or Yahoo if FRED is down; the source is printed),
  Blume-adjusted 2-year weekly beta vs SPY, and a 5% equity risk premium.
  It is blended with after-tax cost of debt by market weights.
- **Balance sheet:** cash, investments, debt and shares all come from the
  latest balance sheet. Share counts are adjusted for stock splits since
  the filing.
- **Scenarios:** bear is growth -5pp, WACC +1pp, terminal -0.5pp. Bull is
  the reverse.
- **Reverse DCF:** solves for the 5-year growth that makes the value equal
  today's price. Compare it with the company's actual history; this is
  often the most useful single line.

## Banks, insurers, REITs

For banks, lenders, insurers and broker-dealers (identified by SEC industry
code), the engine refuses a cash-flow DCF, because operating cash flow minus
capex is not free cash flow for a balance-sheet business. Explain that and
use `fundamentals` for P/E, P/B and ROE instead. Value them by comparing
ROE with P/B: a bank earning 15% on equity can justify a higher P/B than
one earning 8%. For REITs, mention that FFO/AFFO is the usual measure.

## Presenting it

1. Value range (bear / base / bull) against the live price, with upside or
   downside.
2. What the price implies (reverse DCF) against what the company has
   delivered (revenue CAGR, FCF history).
3. Which assumption matters most. Use the sensitivity grid: "every 1pp of
   WACC moves value by about $X".
4. If the terminal value is more than 75% of the value, warn that the
   estimate rests mostly on the distant future.
5. Repeat any `WARNINGS` the engine printed (stale or missing filings data).
6. If FMP estimates are available, compare consensus revenue/EPS growth
   with the growth input and re-run with `--growth` set to consensus.

Don't call a stock cheap or expensive on one model alone. Present ranges
and the assumptions they rest on, and end with: estimates from public data,
not financial advice.
