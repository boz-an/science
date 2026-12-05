"""Fundamentals from SEC EDGAR XBRL company facts (US-GAAP filers).

Annual figures come from 10-K full-year facts. Trailing-twelve-month (TTM)
figures are built as: last fiscal year + current year-to-date - prior
year-to-date, the standard way to roll 10-Q cumulative figures forward.

Balance-sheet items are read only from the latest balance sheet. Companies
change XBRL tags over time, so an item whose newest value is older than that
balance sheet is treated as not reported, never carried forward.
"""

import datetime as dt

from .http import DataError

REVENUE = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense",
           "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet"]
NET_INCOME = ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"]
OPERATING_INCOME = ["OperatingIncomeLoss"]
OCF = ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]
CAPEX = ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"]
ASSETS = ["Assets"]
LIABILITIES = ["Liabilities"]
CASH = ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"]
SHORT_INVEST = ["MarketableSecuritiesCurrent", "ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
                "DebtSecuritiesCurrent"]
EQUITY = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
EPS_DILUTED = ["EarningsPerShareDiluted"]
DILUTED_SHARES = ["WeightedAverageNumberOfDilutedSharesOutstanding"]

# Debt tags, grouped by what they measure.
DEBT_COMBINED = ["DebtLongtermAndShorttermCombinedAmount"]
DEBT_NONCURRENT = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"]
DEBT_CURRENT_ALL = ["DebtCurrent"]  # current portion of long-term debt + short-term borrowings
DEBT_LT_TOTAL = ["LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"]
DEBT_LT_CURRENT = ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"]

# Separate balance-sheet debt lines some filers (REITs especially) use instead
# of a total. Tags within a group can overlap, so a group counts its largest.
DEBT_ITEM_GROUPS = [
    ["NotesPayable", "SeniorNotes", "UnsecuredDebt", "SeniorLongTermNotes", "LongTermNotesPayable",
     "UnsecuredLongTermDebt", "ConvertibleNotesPayable"],
    ["SecuredDebt", "SecuredLongTermDebt"],
    ["LoansPayable", "LongTermLoansPayable"],
    ["LineOfCredit", "LongTermLineOfCredit"],
]

BS_TOLERANCE_DAYS = 7     # items on one balance sheet share its date
STALE_FILINGS_DAYS = 200  # a latest balance sheet this old means SEC's data is missing recent filings
STALE_SHARES_DAYS = 120   # a share count older than this vs the balance sheet is not used
STALE_FLOW_DAYS = 100     # a TTM item this much older than the newest one is flagged

FINANCIAL_TYPES = ("bank", "insurer", "broker")
TYPE_LABELS = {"bank": "bank or lender", "insurer": "insurance carrier", "broker": "broker-dealer",
               "reit": "real estate investment trust", "shell": "blank-check (shell) company"}


def a_label(ctype):
    """'a bank or lender', 'an insurance carrier'."""
    label = TYPE_LABELS[ctype]
    return ("an " if label[0] in "aeiou" else "a ") + label


def _d(s):
    return dt.date.fromisoformat(s)


def _units(facts, concept, unit="USD", ns="us-gaap"):
    node = ((facts.get("facts") or {}).get(ns) or {}).get(concept) or {}
    return (node.get("units") or {}).get(unit) or []


def _rows(facts, concept, unit, forms=("10-K", "10-Q", "10-K/A", "10-Q/A")):
    out = []
    for r in _units(facts, concept, unit):
        if r.get("form") in forms and r.get("val") is not None and r.get("end"):
            out.append(r)
    return out


def _dedupe_latest_filed(rows, key):
    best = {}
    for r in rows:
        k = key(r)
        if k not in best or r.get("filed", "") > best[k].get("filed", ""):
            best[k] = r
    return best


def annual_series(facts, concepts, unit="USD"):
    """{fiscal_year_end: value} of full-year 10-K figures, merging concepts by priority."""
    series = {}
    for concept in concepts:
        rows = [r for r in _rows(facts, concept, unit, ("10-K", "10-K/A")) if r.get("start")]
        rows = [r for r in rows if 340 <= (_d(r["end"]) - _d(r["start"])).days <= 380]
        for end, r in _dedupe_latest_filed(rows, lambda r: r["end"]).items():
            series.setdefault(end, float(r["val"]))
    return dict(sorted(series.items()))


def ttm(facts, concepts, unit="USD", with_parts=False):
    """Trailing twelve months for a flow item. Returns (value, period_end, method) or None.

    Companies switch XBRL concepts over time (e.g. Revenues ->
    RevenueFromContractWithCustomer...), so every candidate concept is
    evaluated and the most recent period wins; list order breaks ties.
    With `with_parts`, a 4th item lists the components as (sign, value, filed).
    """
    best = None
    for concept in concepts:
        r = _ttm_one(facts, concept, unit)
        if r and (best is None or r[1] > best[1]):
            best = r
    if best is None:
        return None
    return best if with_parts else best[:3]


def _ttm_one(facts, concept, unit):
    rows = [r for r in _rows(facts, concept, unit) if r.get("start")]
    annual = [r for r in rows if r["form"].startswith("10-K") and 340 <= (_d(r["end"]) - _d(r["start"])).days <= 380]
    if not annual:
        return None
    fy = max(_dedupe_latest_filed(annual, lambda r: r["end"]).values(), key=lambda r: r["end"])
    fy_end = _d(fy["end"])
    ytd = [r for r in rows if _d(r["end"]) > fy_end and abs((_d(r["start"]) - fy_end).days - 1) <= 5]
    if not ytd:
        return float(fy["val"]), fy["end"], "fiscal year (%s)" % concept, [(1, float(fy["val"]), fy.get("filed"))]
    cur = max(_dedupe_latest_filed(ytd, lambda r: r["end"]).values(), key=lambda r: r["end"])
    cur_end, cur_len = _d(cur["end"]), (_d(cur["end"]) - _d(cur["start"])).days
    prior = [
        r for r in rows
        if abs((_d(r["end"]) - (cur_end - dt.timedelta(days=364))).days) <= 8
        and abs((_d(r["end"]) - _d(r["start"])).days - cur_len) <= 8
    ]
    if not prior:
        return (float(fy["val"]), fy["end"], "fiscal year (%s; prior-year YTD missing)" % concept,
                [(1, float(fy["val"]), fy.get("filed"))])
    pr = max(prior, key=lambda r: r.get("filed", ""))
    value = float(fy["val"]) + float(cur["val"]) - float(pr["val"])
    parts = [(1, float(fy["val"]), fy.get("filed")), (1, float(cur["val"]), cur.get("filed")),
             (-1, float(pr["val"]), pr.get("filed"))]
    return value, cur["end"], "TTM = FY + YTD - prior YTD (%s)" % concept, parts


# ------------------------------------------------------------- balance sheet


def balance_sheet_date(facts):
    """Date of the latest balance sheet in 10-K/10-Q filings (from total assets, else equity)."""
    for concepts in (ASSETS, EQUITY):
        ends = [r["end"] for c in concepts for r in _rows(facts, c, "USD") if not r.get("start")]
        if ends:
            return max(ends)
    return None


def instant_at(facts, concepts, ref, tol=BS_TOLERANCE_DAYS):
    """(value, date, concept) of the first concept, in priority order, reported on the
    balance sheet dated `ref`. None when no concept has a value at that date."""
    if ref is None:
        return None
    refd = _d(ref)
    for concept in concepts:
        rows = [r for r in _rows(facts, concept, "USD") if not r.get("start")
                and abs((_d(r["end"]) - refd).days) <= tol]
        if rows:
            r = max(rows, key=lambda r: (-abs((_d(r["end"]) - refd).days), r.get("filed", "")))
            return float(r["val"]), r["end"], concept
    return None


def total_debt(facts, ref):
    """(total debt, method) from the balance sheet dated `ref`, or None if no debt is tagged.

    Tries the tag families in order, so the current portion is never counted twice.
    """
    def at(concepts):
        return instant_at(facts, concepts, ref)

    combined = at(DEBT_COMBINED)
    if combined:
        return combined[0], combined[2]
    noncurrent, current_all = at(DEBT_NONCURRENT), at(DEBT_CURRENT_ALL)
    if noncurrent and current_all:
        return noncurrent[0] + current_all[0], "%s + DebtCurrent" % noncurrent[2]
    st = at(["ShortTermBorrowings"])
    if st:
        st_val, st_name = st[0], " + ShortTermBorrowings"
    else:
        parts = [x for x in (at(["CommercialPaper"]), at(["OtherShortTermBorrowings"])) if x]
        st_val, st_name = sum(x[0] for x in parts), "".join(" + " + x[2] for x in parts)
    lt_total = at(DEBT_LT_TOTAL)
    if lt_total:
        return lt_total[0] + st_val, lt_total[2] + st_name
    if noncurrent:
        lt_cur = at(DEBT_LT_CURRENT)
        return (noncurrent[0] + (lt_cur[0] if lt_cur else 0.0) + st_val,
                noncurrent[2] + (" + " + lt_cur[2] if lt_cur else "") + st_name)
    items = []
    for group in DEBT_ITEM_GROUPS:
        found = [x for x in (at([c]) for c in group) if x]
        if found:
            items.append(max(found, key=lambda x: x[0]))
    if items:
        return (sum(x[0] for x in items) + st_val,
                "itemized: " + " + ".join(x[2] for x in items) + st_name)
    if current_all:
        return current_all[0], "DebtCurrent"
    if st_name:
        return st_val, st_name[3:]
    return None


def _period_latest(facts, concepts, unit):
    """(value, period end, concept, filed) of the latest period reported for the first concept that has one."""
    for concept in concepts:
        rows = [r for r in _rows(facts, concept, unit) if r.get("start")]
        if rows:
            r = max(rows, key=lambda r: (r["end"], r.get("filed", "")))
            return float(r["val"]), r["end"], concept, r.get("filed") or r["end"]
    return None


def shares_outstanding(facts, ref=None):
    """((count, as_of, source, split_ref) or None, notes).

    Cover-page count (summing share classes), cross-checked with the diluted
    weighted count. Counts older than the latest balance sheet are not used.
    `split_ref` is the date after which a stock split makes the count stale:
    the as-of date for the cover-page count (a count on a day), the filing
    date for the weighted count (statements issued after a split are restated).
    """
    notes = []
    rows = [r for r in _units(facts, "EntityCommonStockSharesOutstanding", "shares", ns="dei") if r.get("val")]
    cover = None
    if rows:
        last = max(rows, key=lambda r: (r.get("filed", ""), r["end"]))
        same = {r["val"] for r in rows if r.get("accn") == last.get("accn") and r["end"] == last["end"]}
        cover = (float(sum(same)), last["end"], "dei:EntityCommonStockSharesOutstanding", last["end"])
        if ref and (_d(ref) - _d(cover[1])).days > STALE_SHARES_DAYS:
            notes.append("cover-page share count dates from %s, long before the latest balance sheet (%s): not used"
                         % (cover[1], ref))
            cover = None
    diluted = _period_latest(facts, DILUTED_SHARES, "shares")
    if diluted:
        diluted = (diluted[0], diluted[1], "us-gaap:" + diluted[2], diluted[3])
    if diluted and ref and (_d(ref) - _d(diluted[1])).days > STALE_SHARES_DAYS:
        diluted = None
    if cover and diluted and not (0.7 <= cover[0] / diluted[0] <= 1.3):
        notes.append("cover-page count (%s) and diluted weighted count (%s) differ by more than 30%%: "
                     "using the diluted count" % (format(cover[0], ",.0f"), format(diluted[0], ",.0f")))
        return diluted, notes
    return cover or diluted, notes


# ------------------------------------------------------------ classification


def company_type(sic, facts=None, ref=None):
    """'bank', 'insurer', 'broker', 'reit', 'shell', 'operating' or 'unknown' from the SEC SIC code."""
    if sic is None:
        return "unknown"
    if 6000 <= sic <= 6199:
        return "bank"
    if sic in (6311, 6331, 6351, 6361, 6399):
        return "insurer"
    if sic in (6211, 6221):
        # Broker-dealers run on leverage; asset managers filed under the same code do not.
        a = instant_at(facts, ASSETS, ref) if facts else None
        li = instant_at(facts, LIABILITIES, ref) if facts else None
        if a and li and a[0] > 0:
            return "broker" if li[0] / a[0] >= 0.8 else "operating"
        return "broker"
    if sic == 6798:
        return "reit"
    if sic == 6770:
        return "shell"
    return "operating"


def cagr(series, years=3):
    vals = list(series.values())
    if len(vals) < 2:
        return None
    n = min(years, len(vals) - 1)
    start, end = vals[-1 - n], vals[-1]
    if start <= 0 or end <= 0:
        return None
    return (end / start) ** (1.0 / n) - 1


# ------------------------------------------------------------------- summary


def summarize(facts, sic=None, sic_description=None, today=None):
    """Normalized fundamentals dict. Missing items are None, never guessed."""
    if not (facts.get("facts") or {}).get("us-gaap"):
        raise DataError("no US-GAAP facts for this company (foreign IFRS filer?)")
    ref = balance_sheet_date(facts)
    ctype = company_type(sic, facts, ref)
    out = {"company": facts.get("entityName") or facts.get("_title"), "cik": facts.get("_cik"),
           "source": "SEC EDGAR XBRL company facts", "sic": sic, "industry": sic_description,
           "company_type": ctype, "financial": ctype in FINANCIAL_TYPES, "balance_sheet_date": ref,
           "methods": {}, "warnings": [], "notes": []}

    def flow(name, concepts):
        r = ttm(facts, concepts)
        out[name + "_ttm"] = r[0] if r else None
        out[name + "_ttm_end"] = r[1] if r else None
        out["methods"][name] = r[2] if r else "not reported"

    flow("revenue", REVENUE)
    flow("net_income", NET_INCOME)
    flow("operating_income", OPERATING_INCOME)
    flow("operating_cash_flow", OCF)
    flow("capex", CAPEX)

    names = ("revenue", "net_income", "operating_income", "operating_cash_flow", "capex")
    ends = [out[n + "_ttm_end"] for n in names if out[n + "_ttm_end"]]
    if ends:
        newest = max(ends)
        for n in names:
            e = out[n + "_ttm_end"]
            if e and (_d(newest) - _d(e)).days > STALE_FLOW_DAYS:
                out["warnings"].append("%s runs only to %s while other figures run to %s (the company may have "
                                       "changed how it tags it): not used" % (n.replace("_", " "), e, newest))
                out[n + "_ttm"] = out[n + "_ttm_end"] = None
                out["methods"][n] = "stale: last reported for the period to %s" % e
    if facts.get("_history_note"):
        out["notes"].append(facts["_history_note"])
    today = today or dt.date.today()
    if ref and (today - _d(ref)).days > STALE_FILINGS_DAYS:
        out["warnings"].append("SEC's data for this company ends with the balance sheet of %s, %d days ago: newer "
                               "10-Q/10-K filings are missing from it, so these figures are out of date"
                               % (ref, (today - _d(ref)).days))
    if out["revenue_ttm"] is None and out["net_income_ttm"] is None:
        out["warnings"].append("SEC company facts hold no full-year (10-K) income figures for this filer. It may be "
                               "a new SEC registrant after a reorganization, or tag its statements in a custom "
                               "taxonomy: fundamentals are incomplete")

    ocf, capex = out["operating_cash_flow_ttm"], out["capex_ttm"]
    out["fcf_ttm"] = None
    if ocf is not None and capex is not None:
        if out["operating_cash_flow_ttm_end"] == out["capex_ttm_end"]:
            out["fcf_ttm"] = ocf - capex
        else:
            out["warnings"].append("operating cash flow (to %s) and capex (to %s) cover different periods: "
                                   "free cash flow not computed" % (out["operating_cash_flow_ttm_end"], out["capex_ttm_end"]))

    rev_hist = annual_series(facts, REVENUE)
    ni_hist = annual_series(facts, NET_INCOME)
    ocf_hist = annual_series(facts, OCF)
    capex_hist = annual_series(facts, CAPEX)
    fcf_hist = {k: ocf_hist[k] - capex_hist[k] for k in ocf_hist if k in capex_hist}
    out["history"] = {
        "revenue": dict(list(rev_hist.items())[-6:]),
        "net_income": dict(list(ni_hist.items())[-6:]),
        "fcf": dict(list(fcf_hist.items())[-6:]),
    }
    out["revenue_cagr_3y"] = cagr(rev_hist, 3)
    out["fcf_cagr_3y"] = cagr(fcf_hist, 3)

    for name, concepts in (("cash", CASH), ("short_term_investments", SHORT_INVEST), ("equity", EQUITY)):
        r = instant_at(facts, concepts, ref)
        out[name] = r[0] if r else None
    debt = total_debt(facts, ref)
    out["total_debt"] = debt[0] if debt else None
    out["debt_method"] = debt[1] if debt else None
    if debt and debt[1].startswith("itemized"):
        out["notes"].append("no total-debt tag: debt is the sum of separate balance-sheet lines (%s)" % debt[1][10:])
    if debt is None and ref and not out["financial"]:
        out["notes"].append("no debt is tagged on the balance sheet dated %s: debt treated as zero" % ref)

    sh, sh_notes = shares_outstanding(facts, ref)
    out["notes"].extend(sh_notes)
    out["shares_outstanding"] = sh[0] if sh else None
    out["shares_as_of"] = sh[1] if sh else None
    out["shares_source"] = sh[2] if sh else None
    out["shares_split_ref"] = sh[3] if sh else None
    if not sh:
        out["warnings"].append("no current share count in SEC data (multi-class companies often tag it only "
                               "per class): per-share values and market ratios are unavailable")
    eps = ttm(facts, EPS_DILUTED, unit="USD/shares", with_parts=True)
    out["eps_diluted_ttm"] = eps[0] if eps else None
    out["eps_diluted_ttm_end"] = eps[1] if eps else None
    out["eps_diluted_ttm_parts"] = eps[3] if eps else None

    rev = out["revenue_ttm"]
    if rev:
        for k in ("net_income", "operating_income"):
            v = out[k + "_ttm"]
            out[k.replace("_income", "") + "_margin"] = v / rev if v is not None else None
        out["fcf_margin"] = out["fcf_ttm"] / rev if out["fcf_ttm"] is not None else None
    if out["equity"] and out["equity"] > 0:
        if out["net_income_ttm"] is not None:
            out["roe"] = out["net_income_ttm"] / out["equity"]
        if out["total_debt"] is not None and not out["financial"]:
            out["debt_to_equity"] = out["total_debt"] / out["equity"]
    if out["financial"]:
        out["notes"].append("%s (SIC %s): operating cash flow minus capex is not free cash flow for a "
                            "balance-sheet business, so FCF, EV and debt ratios are left out; use P/E, P/B and ROE"
                            % (TYPE_LABELS[ctype][0].upper() + TYPE_LABELS[ctype][1:], sic))
    elif ctype == "reit":
        out["notes"].append("REIT: FFO/AFFO are the usual earnings measures; FCF here is operating cash flow "
                            "minus capex as filed")
    return out


def _split_factor(splits, after_date):
    f = 1.0
    for t, num, den in splits or []:
        if den and dt.datetime.fromtimestamp(t, dt.timezone.utc).date() > after_date:
            f *= num / den
    return f


def with_price(f, price, splits=None):
    """Add market-value ratios at the given share price.

    `splits` are Yahoo split events [(epoch, numerator, denominator)]. A share
    count dated before a split, and per-share figures filed before it, are
    scaled to post-split shares. Figures filed after a split are already
    restated by the company, so they are left alone.
    """
    m = dict(f)
    m["notes"] = list(f.get("notes") or [])
    m.pop("eps_diluted_ttm_parts", None)
    if splits and f.get("eps_diluted_ttm_parts"):
        eps = sum(sign * val / (_split_factor(splits, _d(filed)) if filed else 1.0)
                  for sign, val, filed in f["eps_diluted_ttm_parts"])
        if abs(eps - f["eps_diluted_ttm"]) > 1e-9 * max(1.0, abs(eps)):
            m["eps_diluted_ttm"] = eps
            m["notes"].append("diluted EPS restated for stock splits after the filings it comes from")
    sh = f.get("shares_outstanding")
    if not sh or not price:
        return m
    ref = f.get("shares_split_ref") or f.get("shares_as_of")
    if ref:
        k = _split_factor(splits, _d(ref))
        if k != 1.0:
            sh *= k
            m["shares_outstanding"], m["split_adjustment"] = sh, k
            m["notes"].append("share count as of %s scaled x%g for stock splits since then" % (f["shares_as_of"], k))

    def ratio(num, den):
        return num / den if num is not None and den is not None and den > 0 else None

    mcap = price * sh
    m.update({"price": price, "market_cap": mcap})
    m["pe"] = ratio(mcap, f.get("net_income_ttm"))
    m["ps"] = ratio(mcap, f.get("revenue_ttm"))
    m["pb"] = ratio(mcap, f.get("equity"))
    m["earnings_yield"] = (f["net_income_ttm"] / mcap) if f.get("net_income_ttm") is not None else None
    if f.get("financial"):
        for k in ("enterprise_value", "net_cash", "p_fcf", "ev_ebit", "fcf_yield"):
            m[k] = None
        return m
    cash = (f.get("cash") or 0.0) + (f.get("short_term_investments") or 0.0)
    debt = f.get("total_debt") or 0.0
    ev = mcap + debt - cash
    m.update({"enterprise_value": ev, "net_cash": cash - debt})
    m["p_fcf"] = ratio(mcap, f.get("fcf_ttm"))
    m["ev_ebit"] = ratio(ev, f.get("operating_income_ttm"))
    m["fcf_yield"] = (f["fcf_ttm"] / mcap) if f.get("fcf_ttm") is not None else None
    return m
