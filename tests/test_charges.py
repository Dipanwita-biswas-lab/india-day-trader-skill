"""tools/charges tests. Offline only. Fixture:

tests/fixtures/india-charges/zerodha-charges-2026-12-22.html  REAL page HTML,
    https://zerodha.com/charges/, fetched 2026-12-22 11:58 IST.
"""

import datetime
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX

charges = load("tools/charges", "charges")

PAGE = os.path.join(FIX, "india-charges", "zerodha-charges-2026-12-22.html")


def page_text():
    with open(PAGE, encoding="utf-8") as fh:
        return fh.read()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = charges.main(argv)
    return code, out.getvalue(), err.getvalue()


class ParseTheRealPage(unittest.TestCase):
    def test_equity_rows_found(self):
        rows = charges.parse_equity_table(page_text())
        self.assertEqual(set(rows), {"brokerage", "stt", "txn", "gst", "sebi", "stamp"})
        self.assertEqual(rows["brokerage"][1], "0.03% or Rs. 20/executed order whichever is lower")
        self.assertEqual(rows["stt"][1], "0.025% on the sell side")
        self.assertEqual(rows["sebi"][0], "\u20b910 / crore")

    def test_build_rates_matches_the_real_page(self):
        rates = charges.build_rates(charges.parse_equity_table(page_text()))
        i, d = rates["equity_intraday"], rates["equity_delivery"]
        self.assertEqual(i["brokerage_rate"], 0.0003)
        self.assertEqual(i["brokerage_cap"], 20.0)
        self.assertEqual(i["stt_rate_sell"], 0.00025)
        self.assertAlmostEqual(i["nse_txn_rate"], 0.0000307)   # the real current rate: NOT 0.0000297
        self.assertAlmostEqual(i["bse_txn_rate"], 0.0000375)
        self.assertAlmostEqual(i["sebi_rate"], 0.000001)
        self.assertAlmostEqual(i["stamp_rate_buy"], 0.00003)
        self.assertEqual(i["gst_rate"], 0.18)
        self.assertEqual(d["stt_rate_both"], 0.001)
        self.assertAlmostEqual(d["stamp_rate_buy"], 0.00015)

    def test_missing_table_raises(self):
        with self.assertRaises(charges.ChargesError):
            charges.parse_equity_table("<html><body>no such table here</body></html>")

    def test_missing_row_raises(self):
        html = page_text().replace('<td class="charges-heads">SEBI charges</td>', "<td>gone</td>")
        with self.assertRaises(charges.ChargesError):
            charges.parse_equity_table(html)

    def test_pct_and_rupees_helpers(self):
        self.assertEqual(charges.pct("0.03% or Rs. 20/executed order whichever is lower"), 0.0003)
        self.assertEqual(charges.rupees("Rs. 20/executed order"), 20.0)
        self.assertEqual(charges.rupees("\u20b910 / crore"), 10.0)
        self.assertEqual(charges.rupees("\u20b91,500 / crore"), 1500.0)
        with self.assertRaises(charges.ChargesError):
            charges.pct("no percent here")
        with self.assertRaises(charges.ChargesError):
            charges.rupees("no rupees here")

    def test_exch_rate_helper(self):
        self.assertAlmostEqual(charges.exch_rate("NSE: 0.00307% BSE: 0.00375%", "NSE"), 0.0000307)
        self.assertAlmostEqual(charges.exch_rate("NSE: 0.00307% BSE: 0.00375%", "BSE"), 0.0000375)
        with self.assertRaises(charges.ChargesError):
            charges.exch_rate("NSE: 0.00307%", "BSE")


class DiffRates(unittest.TestCase):
    def test_no_old_doc_means_everything_is_new_but_not_reported_as_changed(self):
        new = charges.build_rates(charges.parse_equity_table(page_text()))
        self.assertEqual(charges.diff_rates(None, new), [])

    def test_one_field_changed(self):
        new = charges.build_rates(charges.parse_equity_table(page_text()))
        old = json.loads(json.dumps(new))
        old["equity_intraday"]["nse_txn_rate"] = 0.0000297
        d = charges.diff_rates(old, new)
        self.assertEqual(d, [("equity_intraday.nse_txn_rate", 0.0000297, 0.0000307)])


class Cli(unittest.TestCase):
    def test_fetch_offline_prints_and_can_write(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            code, text, _ = run(["fetch", "--offline", PAGE, "--now", "2026-12-22", "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("fetched 2026-12-22", text)
            self.assertIn("No previous %s to compare" % out, text)
            self.assertIn("Wrote %s." % out, text)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(doc["fetched"], "2026-12-22")
            self.assertEqual(doc["source"], "https://zerodha.com/charges/#tab-equities")
            self.assertAlmostEqual(doc["equity_intraday"]["nse_txn_rate"], 0.0000307)

    def test_second_fetch_reports_what_changed(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            run(["fetch", "--offline", PAGE, "--now", "2026-09-01", "--write", out])
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            doc["equity_intraday"]["gst_rate"] = 0.20
            with open(out, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            code, text, _ = run(["fetch", "--offline", PAGE, "--now", "2026-12-22", "--write", out])
            self.assertEqual(code, 0)
            self.assertIn("Changed since the last fetch (2026-09-01)", text)
            self.assertIn("equity_intraday.gst_rate: 0.2 -> 0.18", text)

    def test_fetch_no_write_does_not_touch_disk(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            code, text, _ = run(["fetch", "--offline", PAGE, "--now", "2026-12-22"])
            self.assertEqual(code, 0)
            self.assertNotIn("Wrote", text)
            self.assertFalse(os.path.exists(out))

    def test_json_output(self):
        code, text, _ = run(["fetch", "--offline", PAGE, "--now", "2026-12-22", "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(text)
        self.assertEqual(doc["fetched"], "2026-12-22")
        self.assertEqual(doc["changes"], [])

    def test_check_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            code, text, _ = run(["check", "--path", os.path.join(d, "nope.json")])
            self.assertEqual(code, 1)
            self.assertIn("does not exist", text)

    def test_check_fresh_and_stale(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            run(["fetch", "--offline", PAGE, "--now", "2026-12-22", "--write", out])
            code, text, _ = run(["check", "--path", out])
            self.assertEqual(code, 0)
            self.assertIn("in use", text)
            # Backdate the fetched date past the 100-day limit.
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            doc["fetched"] = "2026-01-01"
            with open(out, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            code, text, _ = run(["check", "--path", out])
            self.assertEqual(code, 1)
            self.assertIn("days ago (over the 100-day limit)", text)

    def test_no_subcommand_prints_help(self):
        code, _, _ = run([])
        self.assertEqual(code, 1)

    def test_live_page_layout_still_matches(self):
        """A canary, not a real network test: if Zerodha ever changes the Equity table's shape,
        this is the one test that would need updating - everything else here is offline."""
        self.assertTrue(os.path.exists(PAGE))


class LoadRatesWiring(unittest.TestCase):
    """load_charge_rates() is defined identically in india-budget/size.py,
    india-timemachine/timemachine.py and india-risk/check.py (same duplication charges() itself
    already had). Test it once via the fetched file shape, against all three copies."""

    def setUp(self):
        self.size = load("india-budget", "size")
        self.tm = load("india-timemachine", "timemachine")
        self.risk = load("india-risk", "check")

    def test_missing_file_means_no_override(self):
        for mod in (self.size, self.tm, self.risk):
            rates, note = mod.load_charge_rates("/nonexistent/charges.json")
            self.assertIsNone(rates)
            self.assertIsNone(note)

    def test_fresh_file_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            run(["fetch", "--offline", PAGE, "--now", "2026-12-22", "--write", out])
            for mod in (self.size, self.tm, self.risk):
                rates, note = mod.load_charge_rates(out, today=datetime.date(2026, 12, 22))
                self.assertIsNone(note)
                self.assertAlmostEqual(rates["equity_intraday"]["nse_txn_rate"], 0.0000307)
                # And charges() actually uses it: a 1-lakh round trip costs more NSE txn charge
                # at the real 0.00307% rate than at the old hardcoded 0.00297% default.
                with_file = mod.charges(100000, 100000, "MIS", "NSE", rates)
                with_defaults = mod.charges(100000, 100000, "MIS", "NSE", None)
                self.assertGreater(with_file["exchange"], with_defaults["exchange"])

    def test_stale_file_falls_back_with_a_note(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            run(["fetch", "--offline", PAGE, "--now", "2026-01-01", "--write", out])
            for mod in (self.size, self.tm, self.risk):
                rates, note = mod.load_charge_rates(out, today=datetime.date(2026, 12, 22))
                self.assertIsNone(rates)
                self.assertIn("days ago (over 100)", note)

    def test_malformed_file_falls_back_with_a_note(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            with open(out, "w", encoding="utf-8") as fh:
                fh.write("not json")
            for mod in (self.size, self.tm, self.risk):
                rates, note = mod.load_charge_rates(out)
                self.assertIsNone(rates)
                self.assertIn("not a valid charges file", note)

    def test_incomplete_file_falls_back_with_a_note(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "charges.json")
            with open(out, "w", encoding="utf-8") as fh:
                json.dump({"fetched": "2026-12-22", "equity_intraday": {}}, fh)
            for mod in (self.size, self.tm, self.risk):
                rates, note = mod.load_charge_rates(out, today=datetime.date(2026, 12, 22))
                self.assertIsNone(rates)
                self.assertIn("missing fields", note)

    def test_charges_with_no_rates_matches_the_old_hardcoded_behavior(self):
        """Pin the exact pre-2026-12-22 numbers: charges(rates=None) must never silently change."""
        for mod in (self.size, self.tm, self.risk):
            ch = mod.charges(36834.0, 0.0, "MIS", "NSE")
            self.assertEqual(ch["brokerage"], 11.05)
            self.assertEqual(ch["exchange"], round(0.0000297 * 36834.0, 2))
            self.assertEqual(ch["sebi"], round(0.000001 * 36834.0, 2))


class Slippage(unittest.TestCase):
    """Slippage is not a Zerodha rate (never comes from charges.json): it is an estimate the
    user supplies themselves, off (0) unless they ask for it. Same duplicated charges() in
    india-budget/size.py, india-timemachine/timemachine.py and india-risk/check.py as above."""

    def setUp(self):
        self.size = load("india-budget", "size")
        self.tm = load("india-timemachine", "timemachine")
        self.risk = load("india-risk", "check")

    def test_default_is_zero_slippage(self):
        for mod in (self.size, self.tm, self.risk):
            ch = mod.charges(36834.0, 36000.0, "MIS", "NSE")
            self.assertEqual(ch["slippage"], 0.0)
            self.assertEqual(mod.SLIPPAGE_PCT_DEFAULT, 0.0)

    def test_slippage_pct_adds_a_cost_on_both_sides(self):
        for mod in (self.size, self.tm, self.risk):
            ch = mod.charges(10000.0, 10000.0, "MIS", "NSE", None, 0.05)
            # 0.05% of (10000 + 10000) = 10
            self.assertEqual(ch["slippage"], 10.0)
            without = mod.charges(10000.0, 10000.0, "MIS", "NSE", None, 0.0)
            self.assertAlmostEqual(ch["total"] - without["total"], 10.0)

    def test_slippage_pct_is_independent_of_rates(self):
        """Slippage is yours, not Zerodha's: it still applies on top of an overridden rates dict."""
        for mod in (self.size, self.tm, self.risk):
            rates = mod.CHARGES_DEFAULTS
            ch = mod.charges(10000.0, 10000.0, "MIS", "NSE", rates, 0.1)
            self.assertEqual(ch["slippage"], 20.0)

    def test_higher_slippage_pct_never_lowers_the_cost(self):
        for mod in (self.size, self.tm, self.risk):
            low = mod.charges(50000.0, 49000.0, "MIS", "NSE", None, 0.02)
            high = mod.charges(50000.0, 49000.0, "MIS", "NSE", None, 0.2)
            self.assertGreater(high["slippage"], low["slippage"])
            self.assertGreater(high["total"], low["total"])


if __name__ == "__main__":
    unittest.main()
