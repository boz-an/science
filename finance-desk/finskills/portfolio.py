"""Portfolio check: live valuation, P&L, risk, concentration and rebalancing.

All values are converted to one base currency (USD unless the user picks
another). Yahoo prices in minor units (GBp pence, ZAc cents, ILA agorot) are
converted to major units first.
"""

import csv
import math
import re

from . import data, indicators as ind
from .risk import var_historical

CASH_SYMBOLS = {"CASH", "$CASH"}
SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}
_CASH_CCY = re.compile(r"^\$?CASH[-:_ ]([A-Z]{3})$")


def cash_currency(symbol, base="USD"):
    """Currency of a cash row (CASH is the base currency, CASH-EUR is euros), or None for a security."""
    if symbol in CASH_SYMBOLS:
        return base
    m = _CASH_CCY.match(symbol)
    return m.group(1) if m else None


def parse_number(text):
    """A number as people type it in a spreadsheet: $1,234.50, 1.234,50 €, 12 %, (300) for -300."""
    v = (text or "").strip()
    neg = v.startswith("(") and v.endswith(")")
    v = re.sub(r"[\s$€£¥%()'\u00a0\u202f]", "", v.strip("()"))
    v = re.sub(r"^[A-Z]{3}|[A-Z]{3}$", "", v)
    if not v:
        return None
    if "," in v and "." in v:
        dec = "," if v.rfind(",") > v.rfind(".") else "."
        v = v.replace("." if dec == "," else ",", "").replace(",", ".")
    elif "," in v:
        head, _, tail = v.rpartition(",")
        # One comma followed by exactly 3 digits is a thousands separator (1,000); otherwise a decimal comma.
        thousands = v.count(",") > 1 or (len(tail) == 3 and head.lstrip("-").isdigit())
        v = v.replace(",", "") if thousands else head + "." + tail
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("not a finite number: %r" % text)
    return -x if neg else x


def fmt_money(x, ccy="USD", dp=0):
    if x is None:
        return "n/a"
    s = format(abs(round(x, dp)), ",.%df" % dp)
    sign = "-" if x < 0 else ""
    return "%s%s%s" % (sign, SYMBOLS[ccy], s) if ccy in SYMBOLS else "%s%s %s" % (sign, s, ccy)


def read_holdings(path):
    """CSV with columns: symbol, shares, [cost_basis per share], [target_weight in %].

    Comma, semicolon or tab separated. Rows for the same symbol (several purchase lots) are merged:
    shares add up, the cost basis becomes the share-weighted average, target weights add up.
    """
    with open(path, newline="", encoding="utf-8-sig") as fh:
        text = fh.read()
    first = text.splitlines()[0] if text.strip() else ""
    delim = max((";", "\t", ","), key=first.count) if first else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    fields = {f.strip().lower(): f for f in (reader.fieldnames or []) if f}
    if "symbol" not in fields or not ({"shares", "quantity", "qty"} & set(fields)):
        raise ValueError("holdings CSV needs 'symbol' and 'shares' columns (found: %s)"
                         % (", ".join(fields) or "no header"))
    qname = next(n for n in ("shares", "quantity", "qty") if n in fields)
    cname = next((n for n in ("cost_basis", "cost") if n in fields), None)
    tname = next((n for n in ("target_weight", "target") if n in fields), None)

    def num(row, name, line_no):
        if not name:
            return None
        raw = row.get(fields[name]) or ""
        try:
            return parse_number(raw)
        except ValueError:
            raise ValueError("line %d: %s %r is not a number" % (line_no, name, raw.strip()))

    merged, order = {}, []
    for line_no, row in enumerate(reader, start=2):
        sym = (row.get(fields["symbol"]) or "").strip().upper()
        if not sym or sym.startswith("#"):
            continue
        shares = num(row, qname, line_no)
        if shares is None:
            raise ValueError("line %d: %s has no share count" % (line_no, sym))
        cb, tw = num(row, cname, line_no), num(row, tname, line_no)
        if cb is not None and cb <= 0:
            raise ValueError("line %d: %s cost basis must be positive" % (line_no, sym))
        if sym not in merged:
            merged[sym] = {"symbol": sym, "shares": 0.0, "_cost": 0.0, "_cost_ok": True, "target_weight": None, "lots": 0}
            order.append(sym)
        m = merged[sym]
        m["shares"] += shares
        m["lots"] += 1
        if cb is None:
            m["_cost_ok"] = False
        else:
            m["_cost"] += cb * shares
        if tw is not None:
            m["target_weight"] = (m["target_weight"] or 0.0) + tw
    rows = []
    for sym in order:
        m = merged[sym]
        if cash_currency(sym) is None:
            if m["shares"] < 0:
                raise ValueError("%s: negative share count (short positions are not supported)" % sym)
            if m["shares"] == 0:
                continue  # a closed position left in a brokerage export
        m["cost_basis"] = m["_cost"] / m["shares"] if m["_cost_ok"] and m["shares"] > 0 and m["_cost"] > 0 else None
        rows.append({k: m[k] for k in ("symbol", "shares", "cost_basis", "target_weight", "lots")})
    if not rows:
        raise ValueError("no holdings found in %s" % path)
    return rows


class _FX:
    """Converts a currency to the base currency, today and on past dates."""

    def __init__(self, base, fx_bars):
        self.base = base
        self.now, self.hist = {base: 1.0}, {}
        for ccy, b in (fx_bars or {}).items():
            self.now[ccy] = b.meta.get("regularMarketPrice") or b.c[-1]
            self.hist[ccy] = (b.dates(), b.c)

    def rate(self, ccy):
        if ccy not in self.now:
            raise ValueError("no %s->%s exchange rate loaded" % (ccy, self.base))
        return self.now[ccy]

    def on(self, ccy, day):
        if ccy == self.base:
            return 1.0
        dates, closes = self.hist[ccy]
        return data.value_on_or_before(dates, closes, day)

    def first_date(self, ccy):
        return None if ccy == self.base else self.hist[ccy][0][0]


def benchmark_currency(bars, base):
    """(currency, warning or None). An index without a currency is used as quoted."""
    try:
        return position_currency(bars)[0], None
    except ValueError:
        return base, ("benchmark %s has no currency in Yahoo's data: its returns are used as quoted, without "
                      "currency conversion" % bars.symbol)


def position_currency(bars):
    ccy, unit = data.major_currency(bars.meta.get("currency"))
    if ccy is None:
        raise ValueError("Yahoo gives no currency for %s" % bars.symbol)
    return ccy, unit


def analyze(holdings, bars_by_symbol, bench_bars, max_weight=20.0, corr_flag=0.85, base="USD", fx_bars=None):
    """`fx_bars`: {currency: Bars of one unit of it priced in `base`} for every non-base currency."""
    fx = _FX(base, fx_bars)
    positions, total, cash, warnings = [], 0.0, 0.0, []
    for h in holdings:
        cash_ccy = cash_currency(h["symbol"], base)
        if cash_ccy:
            cash += h["shares"] * fx.rate(cash_ccy)
            continue
        b = bars_by_symbol[h["symbol"]]
        ccy, unit = position_currency(b)
        price = (b.meta.get("regularMarketPrice") or b.c[-1]) * unit
        rate = fx.rate(ccy)
        value = price * h["shares"] * rate
        p = {"symbol": h["symbol"], "shares": h["shares"], "currency": ccy, "price": price, "fx_rate": rate,
             "value": value, "day_change_pct": (b.c[-1] / b.c[-2] - 1) * 100 if len(b.c) > 1 else None}
        if h.get("cost_basis"):
            cb = h["cost_basis"]
            p["unrealized_pct"] = (price / cb - 1) * 100
            p["unrealized_pnl"] = (price - cb) * h["shares"] * rate
            if cb / price > 20 or price / cb > 20:
                warnings.append("%s: cost basis %s %s is %.0fx the price %s %s. Enter cost basis per share in %s "
                                "(for London stocks: pounds, not pence)." % (
                                    h["symbol"], format(cb, ",.2f"), ccy, max(cb / price, price / cb),
                                    format(price, ",.2f"), ccy, ccy))
        if h.get("target_weight") is not None:
            p["target_weight"] = h["target_weight"]
        if h.get("lots", 1) > 1:
            p["lots"] = h["lots"]
        positions.append(p)
        total += value
    nav = total + cash
    for p in positions:
        p["weight"] = p["value"] / nav * 100 if nav else 0.0
    if any(p["currency"] != base for p in positions):
        warnings.append("values in %s at today's exchange rates; unrealized P&L is measured in each stock's own "
                        "currency and leaves out currency gains or losses since purchase" % base)

    # Daily returns in the base currency, on dates every series has.
    bench_ccy, bench_warning = benchmark_currency(bench_bars, base)
    if bench_warning:
        warnings.append(bench_warning)
    ccys = {p["currency"] for p in positions} | {bench_ccy}
    starts = [fx.first_date(c) for c in ccys if fx.first_date(c)]
    date_sets = [set(bars_by_symbol[p["symbol"]].dates()) for p in positions] + [set(bench_bars.dates())]
    common = sorted(d for d in set.intersection(*date_sets) if not starts or d >= max(starts))[-253:]

    def base_series(b, ccy):
        m = dict(zip(b.dates(), b.adj))
        return [m[d] * fx.on(ccy, d) for d in common]

    series = {p["symbol"]: base_series(bars_by_symbol[p["symbol"]], p["currency"]) for p in positions}
    bench_px = base_series(bench_bars, bench_ccy)
    rets = {s: ind.pct_returns(px) for s, px in series.items()}
    bench_r = ind.pct_returns(bench_px)
    w = {p["symbol"]: p["value"] / nav for p in positions} if nav else {}
    n = len(bench_r)
    port_r = [sum(w[s] * rets[s][i] for s in rets) for i in range(n)]

    risk = {"days_used": n}
    if n >= 30:
        var95, es95 = var_historical(port_r, 0.95)
        risk.update({
            "ann_vol": ind.ann_vol(port_r), "beta": ind.beta(port_r, bench_r),
            "var95_1d_pct": var95 * 100, "var95_1d": var95 * nav,
            "es95_1d": es95 * nav,
        })
        eq = [1.0]
        for r in port_r:
            eq.append(eq[-1] * (1 + r))
        risk["max_drawdown_1y_pct"] = ind.max_drawdown(eq)[0] * 100
        risk["return_1y_pct"] = (eq[-1] - 1) * 100
        risk["benchmark_return_1y_pct"] = (bench_px[-1] / bench_px[0] - 1) * 100
        var_p = ind.stdev(port_r) ** 2
        for p in positions:
            r = rets[p["symbol"]]
            p["risk_contribution_pct"] = (w[p["symbol"]] * ind.covariance(r, port_r) / var_p * 100) if var_p else None
            p["beta"] = ind.beta(r, bench_r)
    else:
        warnings.append("only %d common trading days: risk figures need at least 30" % n)

    pairs = []
    syms = list(rets)
    for i in range(len(syms)):
        for j in range(i + 1, len(syms)):
            c = ind.correlation(rets[syms[i]], rets[syms[j]])
            if c == c and c >= corr_flag:
                pairs.append((syms[i], syms[j], c))
    pairs.sort(key=lambda x: -x[2])

    return {"base_currency": base, "nav": nav, "invested": total, "cash": cash,
            "positions": sorted(positions, key=lambda p: -p["value"]),
            "risk": risk, "high_correlation_pairs": pairs, "benchmark": bench_bars.symbol, "warnings": warnings,
            "suggestions": suggestions(positions, risk, pairs, nav, cash, max_weight, base)}


def suggestions(positions, risk, pairs, nav, cash, max_weight, base="USD"):
    out = []
    for p in positions:
        tw = p.get("target_weight")
        if tw is None and p["weight"] > max_weight:
            trim = (p["weight"] - max_weight) / 100 * nav
            out.append("%s is %.1f%% of the portfolio (limit %.0f%%): trimming ~%s would bring it to the limit"
                       % (p["symbol"], p["weight"], max_weight, fmt_money(trim, base)))
        elif tw is not None and tw > max_weight:
            out.append("%s: your %.0f%% target is above the %.0f%% single-position limit used for these checks"
                       % (p["symbol"], tw, max_weight))
        if p.get("unrealized_pct") is not None and p["unrealized_pct"] <= -25:
            out.append("%s is %.0f%% below cost: re-check the thesis; in a taxable account a loss harvest may be worth a look"
                       % (p["symbol"], p["unrealized_pct"]))
        rc = p.get("risk_contribution_pct")
        if rc is not None and rc > 1.75 * p["weight"] and rc > 15:
            out.append("%s supplies %.0f%% of portfolio risk on a %.0f%% weight" % (p["symbol"], rc, p["weight"]))
    top3 = sum(sorted((p["weight"] for p in positions), reverse=True)[:3])
    if len(positions) > 3 and top3 > 60:
        out.append("top 3 holdings are %.0f%% of the portfolio: concentrated" % top3)
    for a, b, c in pairs[:5]:
        out.append("%s and %s move together (correlation %.2f): they diversify each other little" % (a, b, c))
    beta = risk.get("beta")
    if beta is not None and beta == beta and beta > 1.3:
        out.append("portfolio beta %.2f: a 10%% market drop implies roughly a %.0f%% drop" % (beta, beta * 10))
    if nav and cash / nav > 0.25:
        out.append("%.0f%% in cash: deliberate, or idle?" % (cash / nav * 100))
    for p in positions:
        if p.get("target_weight") is None:
            continue
        diff = (p["target_weight"] - p["weight"]) / 100 * nav
        if abs(diff) >= max(0.01 * nav, 1):
            shares = diff / (p["price"] * p["fx_rate"])
            if abs(shares) < 1:
                continue
            out.append("rebalance %s to %.1f%%: %s %d shares (~%s)"
                       % (p["symbol"], p["target_weight"], "buy" if shares > 0 else "sell", abs(int(shares)),
                          fmt_money(abs(diff), base)))
    if not out:
        out.append("no concentration, correlation or drift flags at the current thresholds")
    return out
