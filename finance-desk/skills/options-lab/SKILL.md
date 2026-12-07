---
name: options-lab
description: Option math. Black-Scholes-Merton price and Greeks (delta, gamma, daily theta, vega and rho), implied volatility from a quoted premium, risk-neutral probability of finishing in the money, 1-standard-deviation expected move, and expiry payoffs for multi-leg strategies (spreads, covered calls, straddles, collars, iron condors) with max profit, max loss and breakevens. Uses the live Treasury yield for the expiry and trailing dividends. Use this whenever the user asks what an option is worth, its Greeks, what implied volatility a price means, or how an options strategy pays off.
---

# Options lab

## Running the engine

The engine is `fin.py` in this skill's folder (the folder this file is in).
It needs only Python 3, with nothing to install:

```bash
FIN="/path/to/this/skill/fin.py"
# Live spot and dividends; vol defaults to 30-day historical; rate = Treasury yield nearest the expiry
python3 "$FIN" option call --symbol AAPL --strike 350 --days 30
# Solve implied vol from a quoted premium
python3 "$FIN" option put --symbol AAPL --strike 320 --days 45 --price 6.40
# Fully manual (works offline when --rate is given)
python3 "$FIN" option call --spot 100 --strike 105 --days 60 --vol 0.32 --rate 0.045 --div 0.01
# Strategy payoff at expiry (offline)
python3 "$FIN" payoff "long call 100 5" "short call 110 2"
python3 "$FIN" payoff "long stock 98 x100" "short call 105 2.5" "long put 90 1.2"
```

Payoff legs are `long|short call|put STRIKE PREMIUM [xCONTRACTS]` or
`long|short stock PRICE [xSHARES]`. One contract is 100 shares
(`--multiplier` changes it); a stock leg without a quantity is 100 shares.

The engine does not fetch option chains: Yahoo's chain endpoint needs a
session cookie, and this pack only uses public, keyless endpoints. Ask the
user for the premium from their broker, or use historical volatility and
say so.

**If a command prints `NETWORK BLOCKED`**, this sandbox can't reach the data
sources. `payoff` and fully manual `option` runs work offline. Live spot,
dividends and rates need network access to `query1.finance.yahoo.com` and
`fred.stlouisfed.org`. In Claude the user can allow these under Settings >
Capabilities, in the code execution network settings; on Team and
Enterprise plans an owner sets this in the organization settings.

## Notes when presenting

- Say which volatility was used and where it came from (the `source:` lines).
  Historical vol isn't implied vol: a model price based on historical vol
  is a reference point, not the market price.
- Theta is per calendar day. Vega and rho are per 1 percentage point.
- `P(ITM) risk-neutral` is not a real-world forecast. Present it as "the
  market-implied probability under Black-Scholes assumptions".
- European-style model. For American options it's a close approximation,
  except deep in-the-money puts and calls just before an ex-dividend date.
- If implied vol can't be solved, the error gives the price range the model
  allows. A premium below discounted intrinsic value usually means a typo
  or the wrong option type.
- For payoffs, show the table around the strikes and call out undefined
  risk ("unlimited") plainly.

End with: model estimates, not financial advice. Options can lose 100% of
the premium, and short options can lose more than the premium.
