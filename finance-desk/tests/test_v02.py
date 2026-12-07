"""Offline tests for the 0.2 changes: network-block detection, currencies, banks, splits,
debt, portfolio parsing, skill packaging. No network: every fetch is stubbed.

Run with  python3 -m unittest discover -s tests
"""

import io
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from finskills import __version__, data, fundamentals, http, options, portfolio, reports, risk  # noqa: E402
from finskills.cli import main  # noqa: E402
from test_finskills import synthetic_bars  # noqa: E402

DAY = 86400


def epoch(iso):
    import datetime as dt
    return int(dt.datetime.fromisoformat(iso).replace(tzinfo=dt.timezone.utc).timestamp())


def inst(end, val, filed=None, form="10-Q"):
    return {"end": end, "val": val, "form": form, "filed": filed or end, "accn": filed or end}


def flow(start, end, val, filed, form="10-Q"):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed, "accn": filed}


def facts_with(gaap=None, dei=None, usd_shares=None):
    g = {k: {"units": {"USD": v}} for k, v in (gaap or {}).items()}
    for k, v in (usd_shares or {}).items():
        g[k] = {"units": {"USD/shares": v}}
    return {"entityName": "Test Co", "facts": {"us-gaap": g, "dei": dei or {}}}


class FakeHTTPError(urllib.error.HTTPError):
    def __init__(self, code, body=b"", headers=None):
        super().__init__("https://x.test/", code, "err", headers or {}, io.BytesIO(body))


# ------------------------------------------------------------------- network


class TestNetwork(unittest.TestCase):
    def setUp(self):
        os.environ["FINDESK_NO_CACHE"] = "1"

    def test_user_agent_is_honest(self):
        self.assertTrue(http.DEFAULT_UA.startswith("finance-desk/"))
        self.assertNotIn("Mozilla", http.DEFAULT_UA)
        self.assertNotIn("@", http.DEFAULT_UA)

    def test_request_headers(self):
        sent = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            sent.update({k.lower(): v for k, v in req.header_items()})
            return Resp(b"ok")

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            self.assertEqual(http.fetch("https://fred.stlouisfed.org/x"), b"ok")
        self.assertEqual(sent["user-agent"], http.DEFAULT_UA)
        self.assertNotIn("accept", sent)  # FRED stalls on "Accept: */*" from a non-browser client

    def test_unreachable_reasons(self):
        import socket
        self.assertTrue(http._is_unreachable(OSError("Tunnel connection failed: 403 Forbidden")))
        self.assertTrue(http._is_unreachable(socket.gaierror(-2, "Name or service not known")))
        self.assertFalse(http._is_unreachable(OSError("timed out")))

    def test_proxy_block_vs_origin_refusal(self):
        self.assertTrue(http._is_proxy_block(FakeHTTPError(407)))
        self.assertTrue(http._is_proxy_block(FakeHTTPError(403, b"Host not allowed by egress policy")))
        self.assertTrue(http._is_proxy_block(FakeHTTPError(403, headers={"X-Deny-Reason": "host_not_allowed"})))
        # SEC's own refusal page must stay an ordinary error, not "network blocked".
        self.assertFalse(http._is_proxy_block(FakeHTTPError(403, b"<title>SEC.gov | Request Rate Threshold Exceeded</title>")))
        self.assertFalse(http._is_proxy_block(FakeHTTPError(404, b"not allowed")))

    def test_blocked_tunnel_raises_once_and_lists_domains(self):
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append(req.full_url)
            raise urllib.error.URLError(OSError("Tunnel connection failed: 403 Forbidden"))

        with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("time.sleep"):
            with self.assertRaises(http.NetworkBlocked) as ctx:
                http.fetch("https://query1.finance.yahoo.com/v8/finance/chart/AAPL")
        self.assertEqual(len(calls), 1)  # an allowlist answer is not retried
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("NETWORK BLOCKED"))
        for host in http.REQUIRED_HOSTS:
            self.assertIn(host, msg)

    def test_dns_failure_is_blocked_after_retries(self):
        import socket

        def fake_urlopen(req, timeout=None):
            raise urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))

        with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("time.sleep"):
            with self.assertRaises(http.NetworkBlocked):
                http.fetch("https://fred.stlouisfed.org/x")

    def test_origin_404_is_plain_error(self):
        def fake_urlopen(req, timeout=None):
            raise FakeHTTPError(404, b"not found")

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            with self.assertRaises(http.DataError) as ctx:
                http.fetch("https://query1.finance.yahoo.com/x")
        self.assertNotIsInstance(ctx.exception, http.NetworkBlocked)

    def test_cli_reports_block_once(self):
        def blocked(sym, now=None):
            raise http.NetworkBlocked(http.blocked_message("query1.finance.yahoo.com", "Tunnel connection failed"))

        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(data, "quote", blocked), redirect_stderr(err), redirect_stdout(out):
            rc = main(["quote", "AAPL", "MSFT", "SPY"])
        self.assertEqual(rc, 2)
        self.assertEqual(err.getvalue().count("NETWORK BLOCKED"), 1)


# ---------------------------------------------------------------------- data


class TestData(unittest.TestCase):
    def test_parse_chart_events(self):
        payload = {"chart": {"result": [{
            "meta": {"symbol": "X", "currency": "USD"}, "timestamp": [1, 2],
            "indicators": {"quote": [{"open": [1, 2], "high": [1, 2], "low": [1, 2], "close": [1, 2], "volume": [1, 1]}]},
            "events": {"dividends": {"5": {"date": 5, "amount": 0.25}},
                       "splits": {"9": {"date": 9, "numerator": 4, "denominator": 1}}},
        }], "error": None}}
        b = data.parse_chart(payload, "X")
        self.assertEqual(b.dividends, [(5, 0.25)])
        self.assertEqual(b.splits, [(9, 4.0, 1.0)])
        self.assertEqual(b.currency, "USD")

    def test_currencies(self):
        self.assertEqual(data.major_currency("GBp"), ("GBP", 0.01))
        self.assertEqual(data.major_currency("ZAc"), ("ZAR", 0.01))
        self.assertEqual(data.major_currency("EUR"), ("EUR", 1.0))
        self.assertEqual(data.major_currency(None), (None, 1.0))

    def test_benchmarks_and_listings(self):
        self.assertEqual(data.default_benchmark("SAP.DE"), "^GDAXI")
        self.assertEqual(data.default_benchmark("OMV.VI"), "^ATX")
        self.assertEqual(data.default_benchmark("VOD.L"), "^FTSE")
        self.assertEqual(data.default_benchmark("BRK-B"), "SPY")
        self.assertEqual(data.default_benchmark("^GSPC"), "SPY")
        for s in ("AAPL", "BRK-B", "BF-B"):
            self.assertTrue(data.is_us_listing(s), s)
        for s in ("SAP.DE", "VOD.L", "7203.T", "^GSPC", "EURUSD=X", "BTC-USD"):
            self.assertFalse(data.is_us_listing(s), s)

    def test_non_us_listing_needs_no_sec_identity(self):
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": ""}):
            with self.assertRaises(data.DataError) as ctx:
                data.sec_cik("SAP.DE")
        self.assertIn("US-listed", str(ctx.exception))

    def test_sec_identity_required(self):
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": ""}):
            with self.assertRaises(data.DataError) as ctx:
                data.sec_headers()
        self.assertIn("SEC_USER_AGENT", str(ctx.exception))

    def test_value_on_or_before(self):
        d = ["2024-01-02", "2024-01-03", "2024-01-05"]
        self.assertEqual(data.value_on_or_before(d, [1, 2, 3], "2024-01-04"), 2)
        self.assertEqual(data.value_on_or_before(d, [1, 2, 3], "2024-01-05"), 3)
        self.assertIsNone(data.value_on_or_before(d, [1, 2, 3], "2024-01-01"))

    def test_trailing_dividend_yield(self):
        b = synthetic_bars(n=400)
        last = b.t[-1]
        b.dividends = [(last - 400 * DAY, 9.0), (last - 300 * DAY, 0.5), (last - 30 * DAY, 0.5)]
        self.assertAlmostEqual(data.trailing_dividend_yield(b, 50.0), 0.02)
        b.dividends = []
        self.assertIsNone(data.trailing_dividend_yield(b, 50.0))

    def test_risk_free_fallbacks(self):
        seen = []

        def fred(series, today=None):
            seen.append(series)
            return {"series": series, "date": "2026-12-01", "value": 4.1}

        with mock.patch.object(data, "fred_latest", fred):
            r, src = data.risk_free_rate(30)
            data.risk_free_rate(3650)
        self.assertAlmostEqual(r, 0.041)
        self.assertEqual(src, "FRED DGS1MO 2026-12-01")
        self.assertEqual(seen, ["DGS1MO", "DGS10"])

        def fred_down(series, today=None):
            raise data.DataError("timeout")

        tnx = synthetic_bars("^TNX", n=5)
        tnx.meta["regularMarketPrice"] = 4.25
        with mock.patch.object(data, "fred_latest", fred_down), mock.patch.object(data, "chart", lambda *a, **k: tnx):
            r, src = data.risk_free_rate(3650)
        self.assertAlmostEqual(r, 0.0425)
        self.assertIn("^TNX", src)

        def chart_down(*a, **k):
            raise data.DataError("down")

        with mock.patch.object(data, "fred_latest", fred_down), mock.patch.object(data, "chart", chart_down):
            with self.assertRaises(data.DataError) as ctx:
                data.risk_free_rate(30)
        self.assertIn("--rate", str(ctx.exception))  # never a silent default


# -------------------------------------------------------------- fundamentals


REF = "2024-06-30"


class TestDebt(unittest.TestCase):
    def debt(self, **tags):
        f = facts_with({"Assets": [inst(REF, 1000.0)], **{k: [inst(REF, v)] for k, v in tags.items()}})
        return fundamentals.total_debt(f, REF)

    def test_combined_tag_wins(self):
        self.assertEqual(self.debt(DebtLongtermAndShorttermCombinedAmount=50.0, LongTermDebt=40.0)[0], 50.0)

    def test_noncurrent_plus_debt_current(self):
        self.assertEqual(self.debt(LongTermDebtNoncurrent=60.0, DebtCurrent=2.7, LongTermDebtCurrent=2.0)[0], 62.7)

    def test_total_long_term_plus_short_term_not_double_counted(self):
        # LongTermDebt already includes its current portion.
        v, method = self.debt(LongTermDebt=42.0, LongTermDebtCurrent=3.2, ShortTermBorrowings=12.3)
        self.assertAlmostEqual(v, 54.3)
        self.assertNotIn("LongTermDebtCurrent", method)

    def test_noncurrent_plus_current_portion_plus_paper(self):
        v, _ = self.debt(LongTermDebtNoncurrent=30.0, LongTermDebtCurrent=4.5, CommercialPaper=1.0)
        self.assertAlmostEqual(v, 35.5)

    def test_itemized_lines_when_no_total_tag(self):
        # A REIT's balance sheet: notes, term loans, mortgages, commercial paper; no total-debt tag.
        v, method = self.debt(NotesPayable=26.45, SeniorNotes=26.0, LoansPayable=2.77, SecuredDebt=0.04,
                              CommercialPaper=1.5)
        self.assertAlmostEqual(v, 26.45 + 2.77 + 0.04 + 1.5)  # SeniorNotes overlaps NotesPayable: counted once
        self.assertTrue(method.startswith("itemized"))

    def test_short_term_only(self):
        self.assertEqual(self.debt(CommercialPaper=1.5), (1.5, "CommercialPaper"))

    def test_stale_values_ignored(self):
        f = facts_with({"Assets": [inst(REF, 1000.0)], "LongTermDebt": [inst("2023-06-30", 99.0)]})
        self.assertIsNone(fundamentals.total_debt(f, REF))

    def test_balance_sheet_date(self):
        f = facts_with({"Assets": [inst("2023-12-31", 1.0), inst(REF, 2.0)]})
        self.assertEqual(fundamentals.balance_sheet_date(f), REF)


class TestPredecessor(unittest.TestCase):
    def test_merge_takes_only_history_before_the_move(self):
        new = facts_with({"Revenues": [flow("2026-01-01", "2026-06-30", 201.0, "2026-08-03")]},
                         dei={"EntityCommonStockSharesOutstanding": {"units": {"shares": [inst("2026-07-25", 4.0)]}}})
        old = facts_with({"Revenues": [flow("2025-01-01", "2025-12-31", 332.0, "2026-02-18", "10-K"),
                                       flow("2026-01-01", "2026-06-30", 999.0, "2026-08-03")]},
                         dei={"EntityCommonStockSharesOutstanding": {"units": {"shares": [inst("2026-04-25", 9.0)]}}})
        old["entityName"] = "Old Co"
        merged = data.merge_predecessor(new, old)
        vals = sorted(r["val"] for r in merged["facts"]["us-gaap"]["Revenues"]["units"]["USD"])
        self.assertEqual(vals, [201.0, 332.0])  # the old filer's post-move 10-Q is not used
        self.assertEqual(len(merged["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]), 1)
        self.assertIn("Old Co", merged["_history_note"])

    def test_known_successor(self):
        self.assertEqual(data.PREDECESSOR_CIKS[2115436], 34088)


class TestShares(unittest.TestCase):
    def test_stale_cover_count_falls_back_to_diluted(self):
        dei = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [inst("2023-01-15", 50.0)]}}}
        f = facts_with({"Assets": [inst(REF, 1.0)]}, dei=dei)
        f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"] = {"units": {"shares": [
            flow("2024-04-01", REF, 80.0, "2024-08-01")]}}
        (count, as_of, source, split_ref), notes = fundamentals.shares_outstanding(f, REF)
        self.assertEqual((count, as_of, split_ref), (80.0, REF, "2024-08-01"))
        self.assertIn("Diluted", source)
        self.assertTrue(any("not used" in n for n in notes))


class TestClassification(unittest.TestCase):
    def test_company_type(self):
        self.assertEqual(fundamentals.company_type(6021), "bank")
        self.assertEqual(fundamentals.company_type(6331), "insurer")
        self.assertEqual(fundamentals.company_type(6798), "reit")
        self.assertEqual(fundamentals.company_type(3571), "operating")
        self.assertEqual(fundamentals.company_type(None), "unknown")
        lev = facts_with({"Assets": [inst(REF, 100.0)], "Liabilities": [inst(REF, 92.0)]})
        light = facts_with({"Assets": [inst(REF, 100.0)], "Liabilities": [inst(REF, 40.0)]})
        self.assertEqual(fundamentals.company_type(6211, lev, REF), "broker")
        self.assertEqual(fundamentals.company_type(6211, light, REF), "operating")


def company(revenue_concept="Revenues", ocf_end=REF, sic=None, capex_end=REF, today="2024-09-01"):
    import datetime as dt
    g = {
        "Assets": [inst(REF, 1000.0)],
        "StockholdersEquity": [inst(REF, 400.0)],
        revenue_concept: [flow("2023-01-01", "2023-12-31", 200.0, "2024-02-01", "10-K"),
                          flow("2023-01-01", "2023-06-30", 90.0, "2023-08-01"),
                          flow("2024-01-01", REF, 110.0, "2024-08-01")],
        "NetIncomeLoss": [flow("2023-01-01", "2023-12-31", 40.0, "2024-02-01", "10-K"),
                          flow("2023-01-01", "2023-06-30", 18.0, "2023-08-01"),
                          flow("2024-01-01", REF, 22.0, "2024-08-01")],
        "NetCashProvidedByUsedInOperatingActivities": [
            flow("2023-01-01", "2023-12-31", 60.0, "2024-02-01", "10-K")] + (
            [flow("2023-01-01", "2023-06-30", 25.0, "2023-08-01"), flow("2024-01-01", REF, 35.0, "2024-08-01")]
            if ocf_end == REF else []),
        "PaymentsToAcquirePropertyPlantAndEquipment": [
            flow("2023-01-01", "2023-12-31", 10.0, "2024-02-01", "10-K")] + (
            [flow("2023-01-01", "2023-06-30", 5.0, "2023-08-01"), flow("2024-01-01", REF, 6.0, "2024-08-01")]
            if capex_end == REF else
            [flow("2023-01-01", "2023-03-31", 2.0, "2023-05-01"), flow("2024-01-01", "2024-03-31", 3.0, "2024-05-01")]),
        "LongTermDebt": [inst(REF, 100.0)],
        "CashAndCashEquivalentsAtCarryingValue": [inst(REF, 30.0)],
    }
    dei = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [inst("2024-07-20", 10.0, "2024-08-01")]}}}
    return fundamentals.summarize(facts_with(g, dei=dei), sic, "test industry", today=dt.date.fromisoformat(today))


class TestSummary(unittest.TestCase):
    def test_operating_company(self):
        s = company()
        self.assertAlmostEqual(s["revenue_ttm"], 220.0)
        self.assertAlmostEqual(s["fcf_ttm"], (60 + 35 - 25) - (10 + 6 - 5))
        self.assertAlmostEqual(s["debt_to_equity"], 0.25)
        self.assertEqual(s["warnings"], [])
        m = fundamentals.with_price(s, 50.0)
        self.assertAlmostEqual(m["enterprise_value"], 500 + 100 - 30)
        self.assertAlmostEqual(m["pb"], 500 / 400.0)

    def test_revenue_net_of_interest(self):
        self.assertAlmostEqual(company("RevenuesNetOfInterestExpense")["revenue_ttm"], 220.0)

    def test_stale_flow_is_dropped_not_used(self):
        s = company(ocf_end="2023-12-31")
        self.assertIsNone(s["operating_cash_flow_ttm"])
        self.assertIsNone(s["fcf_ttm"])
        self.assertTrue(any("operating cash flow runs only to 2023-12-31" in w and w.endswith("not used")
                            for w in s["warnings"]))

    def test_fcf_period_mismatch(self):
        s = company(capex_end="2024-03-31")  # 91 days behind: not stale, but not the same period
        self.assertIsNone(s["fcf_ttm"])
        self.assertTrue(any("different periods" in w for w in s["warnings"]))

    def test_old_sec_data_is_flagged(self):
        s = company(today="2025-03-01")
        self.assertTrue(any("out of date" in w for w in s["warnings"]))
        self.assertFalse(any("out of date" in w for w in company(today="2024-12-15")["warnings"]))

    def test_labels(self):
        self.assertEqual(fundamentals.a_label("insurer"), "an insurance carrier")
        self.assertEqual(fundamentals.a_label("bank"), "a bank or lender")

    def test_bank(self):
        s = company(sic=6021)
        self.assertTrue(s["financial"])
        self.assertNotIn("debt_to_equity", s)
        m = fundamentals.with_price(s, 50.0)
        for k in ("enterprise_value", "net_cash", "p_fcf", "ev_ebit", "fcf_yield"):
            self.assertIsNone(m[k], k)
        self.assertAlmostEqual(m["pb"], 1.25)
        self.assertAlmostEqual(m["pe"], 500 / 44.0)


class TestSplits(unittest.TestCase):
    """4-for-1 split on 2024-03-01. Statements filed after it are restated; earlier ones are not."""

    SPLIT = [(epoch("2024-03-01"), 4.0, 1.0)]

    def summary(self, cover_end, bs_date=REF):
        g = {"Assets": [inst(bs_date, 1.0)], "StockholdersEquity": [inst(bs_date, 400.0)],
             "NetIncomeLoss": [flow("2023-01-01", "2023-12-31", 40.0, "2024-02-01", "10-K")]}
        eps = [flow("2023-01-01", "2023-12-31", 8.0, "2024-02-01", "10-K"),   # pre-split filing
               flow("2023-01-01", "2023-06-30", 0.9, "2024-08-01"),           # restated comparative
               flow("2024-01-01", REF, 1.25, "2024-08-01")]
        dei = {"EntityCommonStockSharesOutstanding": {"units": {"shares": [inst(cover_end, 100.0, "2024-08-01")]}}}
        return fundamentals.summarize(facts_with(g, dei=dei, usd_shares={"EarningsPerShareDiluted": eps}))

    def test_eps_mixes_pre_and_post_split_filings_correctly(self):
        s = self.summary("2024-07-20")
        self.assertAlmostEqual(s["eps_diluted_ttm"], 8.0 + 1.25 - 0.9)  # raw, as filed
        m = fundamentals.with_price(s, 10.0, self.SPLIT)
        self.assertAlmostEqual(m["eps_diluted_ttm"], 8.0 / 4 + 1.25 - 0.9)
        self.assertNotIn("eps_diluted_ttm_parts", m)
        self.assertEqual(m["shares_outstanding"], 100.0)  # counted after the split: untouched

    def test_share_count_before_split_is_scaled(self):
        # 10-K for 2023 with a cover-page count from 2024-02-15, two weeks before the split.
        m = fundamentals.with_price(self.summary("2024-02-15", bs_date="2023-12-31"), 10.0, self.SPLIT)
        self.assertEqual(m["shares_outstanding"], 400.0)
        self.assertEqual(m["market_cap"], 4000.0)

    def test_no_splits_no_change(self):
        s = self.summary("2024-07-20")
        m = fundamentals.with_price(s, 10.0, [])
        self.assertAlmostEqual(m["eps_diluted_ttm"], s["eps_diluted_ttm"])


# ------------------------------------------------------------------- reports


class TestReports(unittest.TestCase):
    def test_quality_score_normalized(self):
        q, comps, why = reports.quality_score({"revenue_cagr_3y": 0.12, "operating_margin": 0.25, "fcf_ttm": 1.0,
                                               "roe": 0.2, "debt_to_equity": 0.3})
        self.assertEqual(q, 100.0)
        q, comps, why = reports.quality_score({"revenue_cagr_3y": 0.12, "roe": 0.2})
        self.assertIsNone(q)
        self.assertIn("need 3", why)
        q, comps, _ = reports.quality_score({"financial": True, "roe": 0.13, "net_margin": 0.05})
        self.assertAlmostEqual(q, 45 / 75 * 100)

    def base_f(self, **kw):
        f = {"price": 50.0, "shares_outstanding": 10.0, "market_cap": 500.0, "fcf_ttm": 30.0, "revenue_cagr_3y": 0.06,
             "net_cash": 20.0, "total_debt": 0.0, "history": {"fcf": {}}, "company_type": "operating", "financial": False}
        f.update(kw)
        return f

    def test_valuation_refuses_banks(self):
        f = self.base_f(financial=True, company_type="bank", sic=6021, industry="National commercial banks")
        with self.assertRaises(data.DataError) as ctx:
            reports.valuation_report("JPM", f=f)
        self.assertIn("cash-flow DCF would mislead", str(ctx.exception))

    def test_valuation_with_own_wacc_needs_no_rate(self):
        def no_rate(*a, **k):
            raise AssertionError("risk-free rate fetched although --wacc was given")

        with mock.patch.object(data, "risk_free_rate", no_rate):
            v = reports.valuation_report("TEST", wacc=0.09, terminal=0.03, f=self.base_f())
        self.assertIsNone(v["inputs"]["risk_free"])
        mid = v["sensitivity"]["rows"][2]
        self.assertAlmostEqual(mid["wacc"], 0.09)
        self.assertAlmostEqual(v["sensitivity"]["terminal_growth"][2], 0.03)
        self.assertAlmostEqual(mid["values"][2], v["scenarios"]["base"]["value_per_share"])

    def test_option_iv_error_explains(self):
        with self.assertRaises(ValueError) as ctx:
            reports.options_report("call", 90, 30, spot=100, rate=0.04, market_price=5.0)
        self.assertIn("no volatility explains", str(ctx.exception))

    def test_option_rate_by_tenor(self):
        seen = []

        def rf(days):
            seen.append(days)
            return 0.04, "stub"

        with mock.patch.object(data, "risk_free_rate", rf):
            reports.options_report("put", 100, 45, spot=100, vol=0.3)
        self.assertEqual(seen, [45])


class TestRisk(unittest.TestCase):
    def test_size_validation(self):
        for kw in ({"risk_pct": 0}, {"risk_pct": 150}, {"max_position_pct": 0}, {"target": 90}):
            args = {"account": 10000, "risk_pct": 1, "entry": 100, "stop": 95, **kw}
            with self.assertRaises(ValueError, msg=str(kw)):
                risk.position_size(**args)

    def test_gap_through_stop_fills_at_open(self):
        gap_down = [(0.90, 0.92, 0.88, 0.90)] * 20
        r = risk.trade_odds(gap_down, 100, 95, 110, 5, paths=50)
        self.assertEqual(r["p_stop_first"], 1.0)
        self.assertEqual(r["gap_fills_pct"], 100.0)
        self.assertAlmostEqual(r["expected_R"], -2.0)  # filled at 90, not at the 95 stop

    def test_gap_through_target_fills_at_open(self):
        gap_up = [(1.15, 1.16, 1.14, 1.15)] * 20
        r = risk.trade_odds(gap_up, 100, 95, 110, 5, paths=50)
        self.assertAlmostEqual(r["expected_R"], 3.0)

    def test_short_trade(self):
        down = [(1.0, 1.001, 0.98, 0.98)] * 50
        r = risk.trade_odds(down, 100, 105, 95, 10, paths=50)
        self.assertEqual(r["p_target_first"], 1.0)


class TestPayoff(unittest.TestCase):
    def test_collar_with_stock_in_shares(self):
        legs = [options.parse_leg(x) for x in ("long stock 98 x100", "short call 105 2.5", "long put 90 1.2")]
        p = options.payoff(legs)
        self.assertAlmostEqual(p["max_profit"], 830.0)
        self.assertAlmostEqual(p["max_loss"], -670.0)
        self.assertAlmostEqual(p["breakevens"][0], 96.7, places=2)

    def test_stock_leg_default_and_quantity(self):
        covered = options.payoff([options.parse_leg("long stock 98"), options.parse_leg("short call 105 2.5")])
        self.assertAlmostEqual(covered["max_profit"], (105 - 98 + 2.5) * 100)
        half = options.payoff([options.parse_leg("long stock 98 x50"), options.parse_leg("short call 105 2.5")])
        self.assertEqual(half["max_loss"], "unlimited")  # 50 shares cannot cover a 100-share call

    def test_bad_quantities(self):
        for leg in ("long call 100 5 x0", "long call 100 5 xabc", "long stock 0"):
            with self.assertRaises(ValueError, msg=leg):
                options.parse_leg(leg)


# ----------------------------------------------------------------- portfolio


def write(text, suffix=".csv"):
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


class TestHoldings(unittest.TestCase):
    def read(self, text):
        path = write(text)
        try:
            return portfolio.read_holdings(path)
        finally:
            os.unlink(path)

    def test_numbers(self):
        cases = {"$1,234.50": 1234.5, "1.234,50 €": 1234.5, "12 %": 12, "(300)": -300, "190,50": 190.5,
                 "1,000": 1000, "1'234.50": 1234.5, "USD 100": 100, "£106.20": 106.2, "": None}
        for text, want in cases.items():
            self.assertEqual(portfolio.parse_number(text), want, text)
        for bad in ("inf", "nan", "abc", "1.234.567"):
            with self.assertRaises(ValueError, msg=bad):
                portfolio.parse_number(bad)

    def test_semicolon_csv_lots_and_cash(self):
        rows = self.read("Symbol;Shares;Cost_Basis;Target_Weight\nsap.de;10;100,00;20\nSAP.DE;30;140,00;\n"
                         "OLD;0;5;\nCASH-EUR;1.000,00;;\nCASH;250;;\n")
        by = {r["symbol"]: r for r in rows}
        self.assertEqual(set(by), {"SAP.DE", "CASH-EUR", "CASH"})
        self.assertEqual(by["SAP.DE"]["shares"], 40.0)
        self.assertAlmostEqual(by["SAP.DE"]["cost_basis"], 130.0)  # (10*100 + 30*140) / 40
        self.assertEqual(by["SAP.DE"]["target_weight"], 20.0)
        self.assertEqual(by["SAP.DE"]["lots"], 2)
        self.assertEqual(by["CASH-EUR"]["shares"], 1000.0)

    def test_missing_cost_on_one_lot_drops_average(self):
        rows = self.read("symbol,shares,cost_basis\nAAA,10,5\nAAA,10,\n")
        self.assertIsNone(rows[0]["cost_basis"])

    def test_errors(self):
        with self.assertRaises(ValueError):
            self.read("ticker,amount\nAAA,1\n")
        with self.assertRaises(ValueError):
            self.read("symbol,shares\nAAA,-5\n")
        with self.assertRaises(ValueError) as ctx:
            self.read("symbol,shares\nAAA,ten\n")
        self.assertIn("line 2", str(ctx.exception))

    def test_cash_symbols(self):
        self.assertEqual(portfolio.cash_currency("CASH", "EUR"), "EUR")
        self.assertEqual(portfolio.cash_currency("CASH-GBP"), "GBP")
        self.assertIsNone(portfolio.cash_currency("USD"))  # USD is an ETF ticker, not cash


def const_fx(symbol, rate, like):
    b = synthetic_bars(symbol, n=len(like), vol=0.0, drift=0.0, start=rate)
    b.t = list(like.t)
    b.meta["regularMarketPrice"] = rate
    return b


class TestPortfolioCurrencies(unittest.TestCase):
    def test_pence_and_base_currency(self):
        vod = synthetic_bars("VOD.L", seed=11, start=106.2, currency="GBp")
        sap = synthetic_bars("SAP.DE", seed=12, start=200.0, currency="EUR")
        spy = synthetic_bars("SPY", seed=13)
        fx = {"GBP": const_fx("GBPEUR=X", 1.17, spy), "USD": const_fx("USDEUR=X", 0.92, spy)}
        holdings = [
            {"symbol": "VOD.L", "shares": 1000.0, "cost_basis": 95.0, "target_weight": None},  # pence by mistake
            {"symbol": "SAP.DE", "shares": 10.0, "cost_basis": None, "target_weight": None},
            {"symbol": "CASH-USD", "shares": 1000.0, "cost_basis": None, "target_weight": None},
        ]
        rep = portfolio.analyze(holdings, {"VOD.L": vod, "SAP.DE": sap}, spy, base="EUR", fx_bars=fx)
        pos = {p["symbol"]: p for p in rep["positions"]}
        self.assertEqual(pos["VOD.L"]["currency"], "GBP")
        self.assertAlmostEqual(pos["VOD.L"]["price"], vod.meta["regularMarketPrice"] / 100)
        self.assertAlmostEqual(pos["VOD.L"]["value"], vod.meta["regularMarketPrice"] / 100 * 1000 * 1.17)
        self.assertAlmostEqual(pos["SAP.DE"]["value"], sap.meta["regularMarketPrice"] * 10)
        self.assertAlmostEqual(rep["cash"], 920.0)
        self.assertTrue(any("pence" in w for w in rep["warnings"]))
        self.assertTrue(any("exchange rates" in w for w in rep["warnings"]))
        self.assertAlmostEqual(sum(p["weight"] for p in rep["positions"]) + rep["cash"] / rep["nav"] * 100, 100.0)

    def test_user_target_overrides_default_limit(self):
        bars = {"AAA": synthetic_bars("AAA", seed=3), "BBB": synthetic_bars("BBB", seed=4)}
        holdings = [{"symbol": "AAA", "shares": 100.0, "cost_basis": None, "target_weight": 30.0},
                    {"symbol": "BBB", "shares": 10.0, "cost_basis": None, "target_weight": None}]
        rep = portfolio.analyze(holdings, bars, synthetic_bars("SPY", seed=5), max_weight=20.0)
        aaa = [x for x in rep["suggestions"] if x.startswith("AAA")]
        self.assertFalse([x for x in aaa if "trimming" in x])  # no trim-to-20% next to a rebalance-to-30%
        self.assertTrue([x for x in aaa if "target is above" in x])

    def test_lots_merged_equal_single_row(self):
        bars = {"AAA": synthetic_bars("AAA", seed=3), "BBB": synthetic_bars("BBB", seed=4)}
        spy = synthetic_bars("SPY", seed=5)
        path_a = write("symbol,shares\nAAA,60\nBBB,10\nAAA,40\n")
        path_b = write("symbol,shares\nAAA,100\nBBB,10\n")
        try:
            a = portfolio.analyze(portfolio.read_holdings(path_a), bars, spy)
            b = portfolio.analyze(portfolio.read_holdings(path_b), bars, spy)
        finally:
            os.unlink(path_a), os.unlink(path_b)
        self.assertAlmostEqual(a["risk"]["var95_1d"], b["risk"]["var95_1d"])
        self.assertAlmostEqual(a["nav"], b["nav"])


# ------------------------------------------------------------------- skills


SKILLS = os.path.join(ROOT, "skills")


class TestSkills(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import build_skills
        self.build = build_skills

    def test_headers_valid(self):
        names = sorted(os.listdir(SKILLS))
        self.assertEqual(len(names), 6)
        for name in names:
            got, desc = self.build.frontmatter(os.path.join(SKILLS, name, "SKILL.md"))
            self.assertEqual(got, name)
            try:
                import yaml
            except ImportError:
                continue
            with open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8") as fh:
                header = yaml.safe_load(fh.read().split("---")[1])
            self.assertEqual(header["description"], desc)

    def test_bad_header_rejected(self):
        path = write("---\nname: x\ndescription: Plan a trade: sizing\n---\n", ".md")
        try:
            with self.assertRaises(ValueError):
                self.build.frontmatter(path)
        finally:
            os.unlink(path)

    def test_launchers_identical(self):
        texts = set()
        for name in os.listdir(SKILLS):
            with open(os.path.join(SKILLS, name, "fin.py"), encoding="utf-8") as fh:
                texts.add(fh.read())
        self.assertEqual(len(texts), 1)

    def test_example_csv_copies_match(self):
        with open(os.path.join(ROOT, "examples", "holdings.example.csv"), encoding="utf-8") as a, \
                open(os.path.join(SKILLS, "portfolio-review", "holdings.example.csv"), encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())

    def test_packages_are_standalone(self):
        with tempfile.TemporaryDirectory() as out:
            with redirect_stdout(io.StringIO()):
                rc = self.build.main(["--out", out])  # builds, then runs each unpacked engine
            self.assertEqual(rc, 0)
            for name in os.listdir(SKILLS):
                with zipfile.ZipFile(os.path.join(out, name + ".skill")) as zf:
                    names = zf.namelist()
                self.assertIn(name + "/SKILL.md", names)
                self.assertIn(name + "/finskills/cli.py", names)
                self.assertFalse([n for n in names if "__pycache__" in n or n.endswith(".pyc")])
                self.assertEqual(sum(n.endswith("SKILL.md") for n in names), 1)
            with zipfile.ZipFile(os.path.join(out, "portfolio-review.skill")) as zf:
                self.assertIn("portfolio-review/holdings.example.csv", zf.namelist())

    def test_packages_reproducible(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            with redirect_stdout(io.StringIO()):
                self.build.main(["--out", a, "--no-test"])
                self.build.main(["--out", b, "--no-test"])
            for name in os.listdir(SKILLS):
                with open(os.path.join(a, name + ".skill"), "rb") as fa, open(os.path.join(b, name + ".skill"), "rb") as fb:
                    self.assertEqual(fa.read(), fb.read(), name)


class TestCliBasics(unittest.TestCase):
    def test_version(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "fin.py"), "--version"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "finance-desk " + __version__)

    def test_skill_launcher_finds_plugin_engine(self):
        r = subprocess.run([sys.executable, os.path.join(SKILLS, "trade-planner", "fin.py"), "--version"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_holdings_example_parses(self):
        rows = portfolio.read_holdings(os.path.join(ROOT, "examples", "holdings.example.csv"))
        self.assertEqual(rows[-1]["symbol"], "CASH")


if __name__ == "__main__":
    unittest.main()
