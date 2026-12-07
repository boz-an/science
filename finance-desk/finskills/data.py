"""Data providers.

Keyless (default):
  * Yahoo Finance chart endpoint: quotes, intraday and daily OHLCV, splits, dividends, FX
  * Yahoo Finance RSS: headlines
  * SEC EDGAR: XBRL company facts (10-K / 10-Q fundamentals) and submissions (industry code)
  * FRED: Treasury yields (risk-free rate)

Optional, only when the user sets keys in the environment:
  * Alpaca market data (ALPACA_API_KEY_ID + ALPACA_API_SECRET_KEY): real-time IEX trades
  * Financial Modeling Prep (FMP_API_KEY): analyst estimates and price targets

This module only reads data. It contains no code that places orders.
"""

import bisect
import datetime as dt
import os
import urllib.parse
import xml.etree.ElementTree as ET

from .http import DataError, NetworkBlocked, fetch, fetch_json

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?{qs}"
YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={sym}&region=US&lang=en-US"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}"
ALPACA_TRADE = "https://data.alpaca.markets/v2/stocks/{sym}/trades/latest?feed={feed}"
FMP_BASE = "https://financialmodelingprep.com/stable/"

INTRADAY = {"1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h"}

# Yahoo quotes some markets in minor units (pence, cents, agorot).
MINOR_UNITS = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01), "ZAC": ("ZAR", 0.01),
               "ILA": ("ILS", 0.01)}

# Default relative-strength benchmark by Yahoo exchange suffix (all verified on Yahoo).
LOCAL_BENCHMARKS = {
    ".DE": "^GDAXI", ".F": "^GDAXI", ".L": "^FTSE", ".PA": "^FCHI", ".AS": "^AEX", ".BR": "^BFX",
    ".MI": "FTSEMIB.MI", ".MC": "^IBEX", ".SW": "^SSMI", ".VI": "^ATX", ".ST": "^OMX", ".CO": "^OMXC25",
    ".HE": "^OMXH25", ".OL": "OBX.OL", ".IR": "^ISEQ", ".LS": "PSI20.LS", ".TO": "^GSPTSE", ".AX": "^AXJO",
    ".T": "^N225", ".HK": "^HSI", ".KS": "^KS11", ".NS": "^NSEI", ".BO": "^BSESN", ".SA": "^BVSP",
    ".MX": "^MXX", ".SI": "^STI", ".TW": "^TWII", ".SS": "000001.SS", ".SZ": "399001.SZ",
}

# Indexes whose Yahoo chart metadata leaves out the currency (checked Dec 2026).
KNOWN_CURRENCIES = {"^STOXX50E": "EUR"}

# Yahoo suffixes of non-US exchanges. US share classes use a dash on Yahoo (BRK-B).
FOREIGN_SUFFIXES = set(LOCAL_BENCHMARKS) | {
    ".NZ", ".JK", ".KL", ".BK", ".TA", ".IS", ".WA", ".PR", ".BD", ".AT", ".NE", ".V", ".CN", ".JO", ".BA",
    ".SN", ".SG", ".MU", ".DU", ".HM", ".BE", ".HA", ".XC", ".TWO", ".KQ", ".SR", ".QA", ".IL", ".RO", ".TL",
    ".RG", ".VS", ".IC", ".CR", ".LM", ".NX", ".AQ",
}

# Treasury constant-maturity series on FRED, by tenor in days.
TREASURY_TENORS = [(30, "DGS1MO"), (91, "DGS3MO"), (182, "DGS6MO"), (365, "DGS1"), (730, "DGS2"),
                   (1095, "DGS3"), (1825, "DGS5"), (2555, "DGS7"), (3650, "DGS10")]
# Yahoo yield indexes used when FRED is unreachable (quoted in percent).
YAHOO_YIELDS = [(91, "^IRX"), (1825, "^FVX"), (3650, "^TNX")]


def norm_symbol(sym):
    s = sym.strip().upper()
    if not s or len(s) > 15 or any(c.isspace() for c in s):
        raise DataError("invalid symbol: %r" % sym)
    return s


def major_currency(code):
    """('GBp' -> ('GBP', 0.01)); major currencies map to themselves with factor 1."""
    if not code:
        return None, 1.0
    if code in MINOR_UNITS:
        return MINOR_UNITS[code]
    return code.upper(), 1.0


def is_us_listing(symbol):
    """False for indexes, currencies, crypto and listings with a non-US exchange suffix."""
    s = symbol.strip().upper()
    if s.startswith("^") or "=" in s or s.endswith("-USD"):
        return False
    return not ("." in s and s[s.rindex("."):] in FOREIGN_SUFFIXES)


def default_benchmark(symbol, currency=None):
    """Local index for non-US listings (by Yahoo suffix), SPY otherwise."""
    s = symbol.upper()
    if "." in s and not s.startswith("^"):
        suffix = s[s.rindex("."):]
        if suffix in LOCAL_BENCHMARKS:
            return LOCAL_BENCHMARKS[suffix]
    return "SPY"


def value_on_or_before(dates, values, day):
    """Value at the last date <= day in an ascending ISO-date series, or None."""
    i = bisect.bisect_right(dates, day) - 1
    return values[i] if i >= 0 else None


# --------------------------------------------------------------------- Yahoo


class Bars:
    """OHLCV series with the chart metadata, splits and dividends Yahoo returns.

    Yahoo's open/high/low/close are split-adjusted; `adj` is also
    dividend-adjusted.
    """

    def __init__(self, symbol, meta, t, o, h, l, c, adj, v, dividends=None, splits=None):
        self.symbol, self.meta = symbol, meta
        self.t, self.o, self.h, self.l, self.c, self.adj, self.v = t, o, h, l, c, adj, v
        self.dividends = dividends or []  # [(epoch, amount per share)]
        self.splits = splits or []        # [(epoch, numerator, denominator)]

    def __len__(self):
        return len(self.c)

    @property
    def tz(self):
        return dt.timezone(dt.timedelta(seconds=int(self.meta.get("gmtoffset") or 0)))

    def dates(self):
        tz = self.tz
        return [dt.datetime.fromtimestamp(x, tz).date().isoformat() for x in self.t]

    @property
    def currency(self):
        return self.meta.get("currency")


def parse_chart(payload, symbol):
    chart = (payload or {}).get("chart") or {}
    if chart.get("error"):
        err = chart["error"]
        raise DataError("Yahoo: %s (%s)" % (err.get("description") or err, symbol))
    results = chart.get("result") or []
    if not results:
        raise DataError("Yahoo returned no data for %s" % symbol)
    r = results[0]
    meta = r.get("meta") or {}
    if not meta.get("currency") and (meta.get("symbol") or symbol) in KNOWN_CURRENCIES:
        meta["currency"] = KNOWN_CURRENCIES[meta.get("symbol") or symbol]
    ts = r.get("timestamp") or []
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    adj_list = ((r.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose")
    cols = {k: q.get(k) or [None] * len(ts) for k in ("open", "high", "low", "close", "volume")}
    adj_list = adj_list or cols["close"]
    out = {k: [] for k in ("t", "o", "h", "l", "c", "adj", "v")}
    for i, t in enumerate(ts):
        c = cols["close"][i] if i < len(cols["close"]) else None
        if c is None:
            continue  # Yahoo pads halted / missing bars with nulls
        o, h, l = cols["open"][i], cols["high"][i], cols["low"][i]
        out["t"].append(t)
        out["o"].append(o if o is not None else c)
        out["h"].append(h if h is not None else c)
        out["l"].append(l if l is not None else c)
        out["c"].append(c)
        a = adj_list[i] if i < len(adj_list) else None
        out["adj"].append(a if a is not None else c)
        out["v"].append(cols["volume"][i] or 0)
    events = r.get("events") or {}
    dividends = sorted(
        (int(d["date"]), float(d["amount"])) for d in (events.get("dividends") or {}).values()
        if d.get("date") is not None and d.get("amount") is not None)
    splits = sorted(
        (int(s["date"]), float(s["numerator"]), float(s["denominator"])) for s in (events.get("splits") or {}).values()
        if s.get("date") is not None and s.get("numerator") and s.get("denominator"))
    return Bars(meta.get("symbol") or symbol, meta, out["t"], out["o"], out["h"], out["l"], out["c"], out["adj"],
                out["v"], dividends, splits)


def chart(symbol, range_="1y", interval="1d", ttl=None):
    sym = norm_symbol(symbol)
    if ttl is None:
        ttl = 20 if interval in INTRADAY else 300
    qs = urllib.parse.urlencode({"range": range_, "interval": interval, "includePrePost": "false", "events": "div|split"})
    url = YAHOO_CHART.format(sym=urllib.parse.quote(sym), qs=qs)
    try:
        payload = fetch_json(url, ttl=ttl)
    except NetworkBlocked:
        raise
    except DataError as exc:
        if "HTTP 404" in str(exc):
            raise DataError("Yahoo Finance does not know the symbol %s (indexes start with ^, e.g. ^GSPC; "
                            "crypto like BTC-USD; non-US listings need a suffix, e.g. SAP.DE, VOD.L)" % sym)
        raise
    bars = parse_chart(payload, sym)
    if not bars.c:
        raise DataError("Yahoo returned no price bars for %s" % sym)
    return bars


def market_state(meta, now=None):
    now = now or dt.datetime.now(dt.timezone.utc).timestamp()
    ctp = meta.get("currentTradingPeriod") or {}

    def inside(name):
        p = ctp.get(name) or {}
        return p.get("start") is not None and p["start"] <= now < p.get("end", 0)

    if inside("regular"):
        return "OPEN"
    if inside("pre"):
        return "PRE-MARKET"
    if inside("post"):
        return "AFTER-HOURS"
    return "CLOSED"


def freshness(meta, now=None):
    """Classify how current the price is: real-time, delayed or last close."""
    now = now or dt.datetime.now(dt.timezone.utc).timestamp()
    t = meta.get("regularMarketTime")
    if not t:
        return {"label": "unknown", "age_seconds": None}
    age = max(0, int(now - t))
    state = market_state(meta, now)
    if state == "OPEN":
        if age <= 120:
            label = "real-time"
        elif age <= 20 * 60:
            label = "delayed ~%d min" % round(age / 60)
        else:
            label = "stale (%d min old; possible halt or feed issue)" % round(age / 60)
    else:
        label = "last regular-session price (market %s)" % state.lower()
    return {"label": label, "age_seconds": age, "market_state": state}


def fmt_time(epoch, gmtoffset=0):
    tz = dt.timezone(dt.timedelta(seconds=int(gmtoffset or 0)))
    return dt.datetime.fromtimestamp(epoch, tz).strftime("%Y-%m-%d %H:%M %z")


def quote(symbol, now=None):
    sym = norm_symbol(symbol)
    day = chart(sym, "1d", "5m", ttl=15)
    m = day.meta
    price = m.get("regularMarketPrice")
    if price is None:
        raise DataError("no price for %s" % sym)
    prev = m.get("previousClose") or m.get("chartPreviousClose")
    q = {
        "symbol": sym,
        "name": m.get("longName") or m.get("shortName") or sym,
        "exchange": m.get("fullExchangeName") or m.get("exchangeName"),
        "currency": m.get("currency"),
        "type": m.get("instrumentType"),
        "price": price,
        "previous_close": prev,
        "change": (price - prev) if prev else None,
        "change_pct": ((price / prev - 1) * 100) if prev else None,
        "day_high": m.get("regularMarketDayHigh"),
        "day_low": m.get("regularMarketDayLow"),
        "volume": m.get("regularMarketVolume"),
        "week52_high": m.get("fiftyTwoWeekHigh"),
        "week52_low": m.get("fiftyTwoWeekLow"),
        "as_of": fmt_time(m["regularMarketTime"], m.get("gmtoffset")) if m.get("regularMarketTime") else None,
        "source": "Yahoo Finance chart API",
    }
    if q["currency"] in MINOR_UNITS:
        q["currency_note"] = "%s = %s/100 (Yahoo quotes this market in minor units)" % (
            q["currency"], MINOR_UNITS[q["currency"]][0])
    q.update(freshness(m, now))
    hi, lo = q["week52_high"], q["week52_low"]
    if hi and lo and hi > lo:
        q["week52_position_pct"] = (price - lo) / (hi - lo) * 100
        q["off_52w_high_pct"] = (price / hi - 1) * 100
    try:
        daily = chart(sym, "3mo", "1d")
        vols = [v for v in daily.v[-61:-1] if v]
        if vols:
            q["avg_volume_3m"] = sum(vols) / len(vols)
            if q["volume"]:
                q["relative_volume"] = q["volume"] / q["avg_volume_3m"]
    except DataError:
        pass
    rt = alpaca_latest_trade(sym)
    if rt:
        q["realtime_trade"] = rt
    return q


def news(symbol, limit=10):
    sym = norm_symbol(symbol)
    raw = fetch(YAHOO_RSS.format(sym=urllib.parse.quote(sym)), ttl=300)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise DataError("could not parse news feed for %s: %s" % (sym, exc))
    items = []
    for it in root.iter("item"):
        items.append({
            "title": (it.findtext("title") or "").strip(),
            "published": (it.findtext("pubDate") or "").strip(),
            "link": (it.findtext("link") or "").strip(),
        })
        if len(items) >= limit:
            break
    return items


def fx_bars(from_ccy, to_ccy, range_="1y"):
    """Daily bars of the price of one `from_ccy` in `to_ccy` (e.g. EUR -> USD: EURUSD=X)."""
    return chart("%s%s=X" % (from_ccy.upper(), to_ccy.upper()), range_, "1d")


def trailing_dividend_yield(bars, price, days=365):
    """Sum of dividends paid over the last `days`, divided by price. None if none were paid."""
    if not bars.dividends or not price or not bars.t:
        return None
    cutoff = bars.t[-1] - days * 86400
    paid = sum(a for t, a in bars.dividends if t > cutoff)
    return paid / price if paid > 0 else None


# -------------------------------------------------------------------- Alpaca


def alpaca_keys():
    kid = os.environ.get("ALPACA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY")
    sec = os.environ.get("ALPACA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")
    return (kid, sec) if kid and sec else None


def alpaca_latest_trade(symbol):
    """Real-time last trade from Alpaca's free IEX feed. None when no keys are set."""
    keys = alpaca_keys()
    if not keys or "^" in symbol or "=" in symbol or "." in symbol or symbol.endswith("-USD"):
        return None  # US stocks only: no indexes, FX, crypto or non-US (suffixed) listings
    alpaca_sym = symbol.replace("-", ".")  # Yahoo BRK-B is BRK.B at Alpaca
    url = ALPACA_TRADE.format(sym=urllib.parse.quote(alpaca_sym), feed=os.environ.get("ALPACA_DATA_FEED", "iex"))
    try:
        data = fetch_json(url, headers={"APCA-API-KEY-ID": keys[0], "APCA-API-SECRET-KEY": keys[1]}, ttl=0)
    except DataError as exc:
        return {"error": str(exc)}
    trade = data.get("trade") or {}
    if "p" not in trade:
        return None
    return {"price": trade["p"], "size": trade.get("s"), "time": trade.get("t"), "source": "Alpaca (%s feed)" % data.get("feed", "iex")}


# ---------------------------------------------------------------------- FRED


def fred_latest(series="DGS10", today=None):
    today = today or dt.date.today()
    start = (today - dt.timedelta(days=60)).isoformat()
    url = FRED_CSV.format(series=urllib.parse.quote(series), start=start)
    # Short timeout, one retry: FRED is sometimes slow, and risk_free_rate falls back to Yahoo.
    raw = fetch(url, ttl=6 * 3600, timeout=10, retries=1).decode("utf-8", "replace")
    for line in reversed(raw.strip().splitlines()[1:]):
        parts = line.split(",")
        if len(parts) == 2 and parts[1].strip() not in (".", ""):
            try:
                return {"series": series, "date": parts[0], "value": float(parts[1])}
            except ValueError:
                continue
    raise DataError("FRED series %s has no value in the last 60 days" % series)


def _nearest(table, days):
    return min(table, key=lambda x: abs(x[0] - days))[1]


def risk_free_rate(days=3650):
    """Treasury yield closest to the horizon, as a decimal, with its source.

    FRED first, then Yahoo's yield indexes. If both fail this raises: a silent
    default rate would quietly move every valuation and option price.
    """
    series = _nearest(TREASURY_TENORS, days)
    try:
        r = fred_latest(series)
        return r["value"] / 100.0, "FRED %s %s" % (series, r["date"])
    except DataError as exc:
        fred_error = str(exc)
    ysym = _nearest(YAHOO_YIELDS, days)
    try:
        b = chart(ysym, "5d", "1d", ttl=600)
        v = b.meta.get("regularMarketPrice") or b.c[-1]
        return v / 100.0, "Yahoo %s %s (FRED unavailable)" % (ysym, b.dates()[-1])
    except DataError as exc:
        raise DataError("no live risk-free rate: FRED %s failed (%s) and Yahoo %s failed (%s). "
                        "Pass the rate yourself (--rate for options, --wacc for valuation)."
                        % (series, fred_error, ysym, exc))


# ----------------------------------------------------------------- SEC EDGAR


def sec_headers():
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        raise DataError(
            "SEC EDGAR asks every client to identify itself with a name and email. Ask the user which "
            "to use, then run the command with it, e.g.  SEC_USER_AGENT=\"Jane Doe jane@example.com\" "
            "python3 fin.py ...  (or export SEC_USER_AGENT once in your shell)"
        )
    return {"User-Agent": ua, "Accept": "application/json"}


def _sec_json(url, ttl, timeout=20):
    try:
        return fetch_json(url, headers=sec_headers(), ttl=ttl, timeout=timeout)
    except NetworkBlocked:
        raise
    except DataError as exc:
        if "HTTP 403" in str(exc):
            raise DataError("SEC refused the request (HTTP 403). SEC_USER_AGENT must be a real name and "
                            "email, e.g. \"Jane Doe jane@example.com\"; SEC also throttles bursts, so wait a "
                            "minute and retry.")
        raise


def sec_cik(symbol):
    sym = norm_symbol(symbol)
    if not is_us_listing(sym):
        raise DataError("SEC filings cover US-listed companies; %s is not a US stock listing, so there are no "
                        "SEC fundamentals for it (price-based analysis still works)" % sym)
    data = _sec_json(SEC_TICKERS, ttl=7 * 86400)
    candidates = {sym, sym.replace(".", "-"), sym.replace("-", ".")}
    for row in data.values():
        if str(row.get("ticker", "")).upper() in candidates:
            return int(row["cik_str"]), row.get("title")
    raise DataError("%s is not in SEC's ticker list (non-US issuer, ETF or fund?)" % sym)


# Companies that moved their listing to a new SEC registrant (a holding-company
# reorganization or redomicile): the ticker points at the new CIK, whose filings
# start at the move, while the history sits under the old one.
PREDECESSOR_CIKS = {
    2115436: 34088,  # ExxonMobil Holdings Corp (Texas, 2026) <- Exxon Mobil Corp
}


def _facts(cik, symbol):
    try:
        return _sec_json(SEC_FACTS.format(cik=cik), ttl=12 * 3600, timeout=40)
    except NetworkBlocked:
        raise
    except DataError as exc:
        if "HTTP 404" in str(exc):
            raise DataError("SEC has no XBRL financial statements for %s (ETF, fund or trust?)" % symbol.upper())
        raise


def merge_predecessor(facts, old):
    """Add the predecessor's us-gaap rows filed before the successor's first 10-K/10-Q.

    Only financial statements are merged: share counts (dei) stay the
    successor's own, and nothing the predecessor filed after the move is used.
    """
    filed = [r.get("filed") for c in (facts.get("facts") or {}).get("us-gaap", {}).values()
             for rows in c.get("units", {}).values() for r in rows
             if r.get("form") in ("10-K", "10-Q") and r.get("filed")]
    if not filed:
        return facts
    cutoff = min(filed)
    gaap = facts["facts"].setdefault("us-gaap", {})
    for concept, body in ((old.get("facts") or {}).get("us-gaap") or {}).items():
        for unit, rows in (body.get("units") or {}).items():
            keep = [r for r in rows if (r.get("filed") or "9999") < cutoff]
            if keep:
                gaap.setdefault(concept, {}).setdefault("units", {}).setdefault(unit, [])
                gaap[concept]["units"][unit] = keep + gaap[concept]["units"][unit]
    facts["_history_note"] = ("history before %s comes from the predecessor filer %s (the company moved to a new SEC "
                              "registrant)" % (cutoff, old.get("entityName") or "of this company"))
    return facts


def sec_company_facts(symbol):
    cik, title = sec_cik(symbol)
    facts = _facts(cik, symbol)
    if cik in PREDECESSOR_CIKS:
        facts = merge_predecessor(facts, _facts(PREDECESSOR_CIKS[cik], symbol))
    facts["_cik"], facts["_title"] = cik, title
    return facts


def sec_industry(cik):
    """(sic code as int or None, description) from the SEC submissions file."""
    sub = _sec_json(SEC_SUBMISSIONS.format(cik=cik), ttl=7 * 86400, timeout=30)
    sic = str(sub.get("sic") or "").strip()
    return (int(sic) if sic.isdigit() else None), (sub.get("sicDescription") or None)


# ----------------------------------------------------------------------- FMP


def fmp_key():
    return os.environ.get("FMP_API_KEY") or None


def fmp(endpoint, **params):
    key = fmp_key()
    if not key:
        raise DataError("FMP_API_KEY is not set (free key: https://site.financialmodelingprep.com/developer/docs)")
    params["apikey"] = key
    return fetch_json(FMP_BASE + endpoint + "?" + urllib.parse.urlencode(params), ttl=3600)


def analyst_estimates(symbol):
    sym = norm_symbol(symbol)
    if not fmp_key():
        raise DataError("analyst estimates need a Financial Modeling Prep key: set FMP_API_KEY "
                        "(free tier at https://site.financialmodelingprep.com/developer/docs)")
    out = {"symbol": sym, "source": "Financial Modeling Prep"}
    for name, ep, extra in (
        ("annual_estimates", "analyst-estimates", {"period": "annual", "limit": 4}),
        ("price_target", "price-target-consensus", {}),
        ("ratings", "grades-consensus", {}),
    ):
        try:
            out[name] = fmp(ep, symbol=sym, **extra)
        except DataError as exc:
            out[name] = {"error": str(exc)}
    return out
