---
name: stock-checkup
description: One-shot health check for a stock. Turns live prices, SEC-filed fundamentals and a DCF into a 0-100 scorecard (trend, timing, risk, quality, valuation), a stance (constructive, neutral or cautious), the reasons behind it, and entry and invalidation levels from support and resistance. Use this whenever the user asks should I buy X, is X a good stock, what do you think of X, analyze or check X, or wants technicals or fundamentals for a stock, including European and other non-US listings (price-based checks only for those). Gives a plan rather than a yes or no.
---

# Stock checkup

A transparent, rule-based checkup. The engine computes every score from
fetched data. Your job is to run it, explain it, and add judgment the
numbers can't hold. Don't change the numbers.

## Running the engine

The engine is `fin.py` in this skill's folder (the folder this file is in).
It needs only Python 3, with nothing to install:

```bash
FIN="/path/to/this/skill/fin.py"
python3 "$FIN" check MSFT            # full scorecard + stance + levels
python3 "$FIN" tech SAP.DE           # technical snapshot only (any listing)
python3 "$FIN" fundamentals MSFT     # SEC-filed fundamentals and ratios
```

Add `--json` for structured output.

**SEC identity.** Fundamentals and valuation come from SEC EDGAR, which
requires a name and email with every request. If a command asks for
`SEC_USER_AGENT`, ask the user which name and email to use. Never invent
one. Then put it in front of every command, because shell variables don't
carry over between commands here:

```bash
SEC_USER_AGENT="Jane Doe jane@example.com" python3 "$FIN" check MSFT
```

Without it, `check` still scores trend, timing and risk, and shows coverage
as "3 of 5 components".

**If a command prints `NETWORK BLOCKED`**, this sandbox can't reach the data
sources. Don't answer from memory. Tell the user that code execution needs
network access to `query1.finance.yahoo.com`, `feeds.finance.yahoo.com`,
`www.sec.gov`, `data.sec.gov` and `fred.stlouisfed.org`. In Claude they
can allow these domains under Settings > Capabilities, in the code execution
network settings; on Team and Enterprise plans an owner sets this in the
organization settings.

## How the scores work

| Component | Weight | Built from |
|---|---|---|
| trend | 25 | price vs 50/200-day averages, 50 vs 200, relative strength vs a benchmark (3m, 12m) |
| timing | 10 | RSI(14): best near 50, penalized when overbought (70 or more) |
| risk | 15 | 1-year volatility and max drawdown |
| quality | 25 | revenue growth, operating margin, positive FCF, ROE, debt/equity (banks and insurers: growth, ROE, net margin) |
| valuation | 25 | base-case DCF value vs price |

- The benchmark is the local index for non-US listings (DAX for `.DE`, ATX
  for `.VI`, FTSE 100 for `.L` and so on) and SPY otherwise.
- Quality is scored only on the inputs SEC data provides. The output lists
  each input's points, so say which were missing.
- A component that can't be scored is left out, and the overall score is
  re-weighted over the rest. `coverage` says how many of the 5 were used.

Stance thresholds: 70 or more constructive, 55 or more neutral-positive,
40 or more neutral, below 40 cautious.

## Presenting it

1. Lead with the stance and overall score, with the coverage. Say the data
   freshness and date.
2. Give the 2-4 strongest positives and negatives the engine listed.
   Repeat any line starting `data:` (a data-quality warning) plainly.
3. Give the levels: the entry zone near support, and where the idea is
   wrong (support minus 1 ATR).
4. Add context the engine can't see, labeled as your judgment: upcoming
   earnings, recent news (the market-pulse skill's `news`), sector
   conditions.
5. For "should I buy", the useful answer is a plan, not yes or no. A plan
   covers where to enter, where you're wrong, and how much to risk. The
   trade-planner skill handles sizing.

## Limits to say out loud when relevant

- The DCF is conservative for heavy-reinvestment compounders, because high
  capex depresses current FCF. If valuation scores near 0 for a quality
  compounder, say so, and offer a valuation run with explicit growth or
  FCF-margin assumptions.
- Banks, insurers and broker-dealers get no DCF (it would mislead); the
  engine says so and shows P/E and P/B instead. REITs are valued on
  operating cash flow minus capex, which differs from FFO/AFFO.
- Fundamentals cover US-GAAP SEC filers. Non-US listings, foreign (IFRS)
  filers and ETFs get the price-based components only.

Close with: rule-based analysis from public data, not financial advice.
