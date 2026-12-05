---
name: trade-planner
description: Plan a trade before taking it. Risk-based position sizing (fixed fraction of the account, stop from a price or ATR, max-position cap, R-multiple targets) and history-based odds that a target is hit before a stop, from a seeded Monte Carlo replay of the stock's own daily bars, with win rate, breakeven win rate and expected R. Use this whenever the user asks how many shares to buy, where to put a stop, how much to risk, what the odds are of reaching a price, or whether a setup's risk and reward are worth it.
---

# Trade planner

The two questions to answer before entering: how much, and is it worth it.

## Running the engine

The engine is `fin.py` in this skill's folder (the folder this file is in).
It needs only Python 3, with nothing to install:

```bash
FIN="/path/to/this/skill/fin.py"
# Size from explicit levels
python3 "$FIN" size --account 50000 --risk 1 --entry 100 --stop 95 --target 112
# Size from the live price, stop = 2 x ATR(14) below it (add --short for a stop above)
python3 "$FIN" size AAPL --account 50000 --risk 1 --atr-mult 2
# Odds: target before stop within N sessions (10,000 replays, seed 7)
python3 "$FIN" odds AAPL --entry 342 --stop 325 --target 375 --days 15
python3 "$FIN" odds AAPL --entry 342 --stop 325 --target 375 --days 15 --years 5 --seed 11
# Levels to anchor entry and stop
python3 "$FIN" tech AAPL
```

Short trades: stop above entry, target below. The engine detects the side
and rejects a target on the wrong side of the entry. Amounts are in the
account's currency; prices are in the stock's currency, so for a foreign
stock make sure the account size and the stock are in the same currency, or
convert first.

**If a command prints `NETWORK BLOCKED`**, this sandbox can't reach the data
sources. Sizing from explicit `--entry` and `--stop` works offline; the rest
needs network access to `query1.finance.yahoo.com`. In Claude the user can
allow it under Settings > Capabilities, in the code execution network
settings; on Team and Enterprise plans an owner sets this in the
organization settings.

## Method

- **Sizing:** shares = (account x risk%) / |entry - stop|. The result is
  capped by `--max-position` (default 25% of the account). The default risk
  is 1% per trade. Suggest 0.25-0.5% while learning or in a RISK-OFF
  regime. If it returns 0 shares, the risk budget is smaller than one
  share's risk.
- **Odds:** the engine replays random 5-day blocks of the stock's real daily
  bars (open, high, low, close relative to the prior close) from the entry
  price. For each path it records which level is touched first.
  - A bar that opens beyond a level fills at the open, so a gap through
    the stop loses more than 1R and a gap through the target wins more.
  - When a single bar spans both levels, it counts the stop. That is the
    pessimistic choice, because daily bars hide the order of touches.
  - The same seed and data always give the same numbers.
- **Expected R** is the average result in units of risk. It is only
  attractive when the win rate clears the **breakeven win rate**
  (risk / (risk + reward)) by a margin.

## Presenting it

Give a compact plan:

| | |
|---|---|
| Entry / stop / target | ... |
| Shares, amount at risk, % of account | ... |
| Odds: target first / stop first / neither | ... |
| Expected R, breakeven win rate | ... |

Then give a verdict: "positive expectancy on this history", "marginal" or
"negative: improve the entry or widen the target". Name the main caveat:
earnings inside the window (check the news), regime change, or gap risk
(the output shows how often paths gapped through a level). Repeat any
`note:` lines, such as an entry far from the current price.

Never place orders. This pack has no trading capability. End with:
history-based estimate, not financial advice.
