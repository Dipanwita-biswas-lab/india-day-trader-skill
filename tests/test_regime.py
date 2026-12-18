import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX

regime = load("tools/regime", "regime")

NIFTY_FIXTURE = os.path.join(FIX, "india-regime", "nifty50-6mo-2026-12-18.json")
VIX_FIXTURE = os.path.join(FIX, "india-regime", "vix-6mo-2026-12-18.json")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = regime.main(argv)
    return code, out.getvalue(), err.getvalue()


class Pure(unittest.TestCase):
    def test_sma_needs_enough_bars(self):
        self.assertIsNone(regime.sma([1, 2, 3], 5))
        self.assertEqual(regime.sma([1, 2, 3, 4, 5], 5), 3.0)

    def test_pct(self):
        self.assertEqual(regime.pct(110, 100), 10.0)
        self.assertEqual(regime.pct(90, 100), -10.0)
        self.assertIsNone(regime.pct(100, 0))

    def test_up_days(self):
        # last 6 closes -> 5 moves to judge
        closes = [100, 101, 99, 102, 103, 104]
        up, n = regime.up_days(closes, 5)
        self.assertEqual(n, 5)
        self.assertEqual(up, 4)  # 100->101 up, 101->99 down, 99->102 up, 102->103 up, 103->104 up

    def test_up_days_shorter_than_window(self):
        up, n = regime.up_days([100, 101, 102], 10)
        self.assertEqual(n, 2)
        self.assertEqual(up, 2)

    def test_vix_band_boundaries(self):
        self.assertEqual(regime.vix_band(12.99), "calm")
        self.assertEqual(regime.vix_band(13.0), "normal")
        self.assertEqual(regime.vix_band(17.99), "normal")
        self.assertEqual(regime.vix_band(18.0), "elevated")
        self.assertEqual(regime.vix_band(24.99), "elevated")
        self.assertEqual(regime.vix_band(25.0), "high")
        self.assertEqual(regime.vix_band(40.0), "high")


DAY = 86400
BASE = 1766000000  # 2025-12-17, a stand-in day: real dates don't matter, day-apart spacing does


class DailyCloses(unittest.TestCase):
    def test_nulls_dropped(self):
        doc = {"timestamp": [BASE, BASE + DAY, BASE + 2 * DAY],
               "indicators": {"quote": [{"close": [3.0, None, 2.0]}]}}
        out = regime.daily_closes(doc)
        self.assertEqual([c for _, c in out], [3.0, 2.0])  # the middle (null) bar is dropped

    def test_oldest_first(self):
        doc = {"timestamp": [BASE + DAY, BASE], "indicators": {"quote": [{"close": [20.0, 10.0]}]}}
        out = regime.daily_closes(doc)
        self.assertEqual([c for _, c in out], [10.0, 20.0])


class NiftyView(unittest.TestCase):
    def test_uptrend(self):
        # a steady climb: last close above a rising 20d avg above a rising 50d avg
        closes = [100 + 0.5 * i for i in range(60)]
        v = regime.nifty_view(closes, __import__("datetime").date(2026, 12, 18))
        self.assertEqual(v["trend"], "uptrend")
        self.assertGreater(v["vs_sma20_pct"], 0)
        self.assertGreater(v["vs_sma50_pct"], 0)

    def test_downtrend(self):
        closes = [200 - 0.5 * i for i in range(60)]
        v = regime.nifty_view(closes, __import__("datetime").date(2026, 12, 18))
        self.assertEqual(v["trend"], "downtrend")

    def test_choppy_when_short_of_history(self):
        closes = [100.0, 101.0, 99.5, 100.5]
        v = regime.nifty_view(closes, __import__("datetime").date(2026, 12, 18))
        self.assertEqual(v["trend"], "choppy")
        self.assertIsNone(v["sma20"])
        self.assertIsNotNone(v["trend_note"])

    def test_choppy_when_averages_do_not_line_up(self):
        # a sharp drop, then a partial recovery: the close is back above its own 20-day
        # average (which only sees the recent bounce) but still below the 50-day average
        # (which remembers the bigger drop) - neither average lines up under the close
        closes = [200 - 3 * i for i in range(30)] + [113 + 0.3 * i for i in range(30)]
        v = regime.nifty_view(closes, __import__("datetime").date(2026, 12, 18))
        self.assertEqual(v["trend"], "choppy")
        self.assertGreater(v["last_close"], v["sma20"])
        self.assertLess(v["last_close"], v["sma50"])

    def test_needs_at_least_two_bars(self):
        with self.assertRaises(regime.RegimeError):
            regime.nifty_view([100.0], __import__("datetime").date(2026, 12, 18))


class VixView(unittest.TestCase):
    def test_calm_band_and_vs_average(self):
        closes = [15.0] * 19 + [10.0]  # 20d avg 14.75, last 10.0: below it and under the calm cutoff
        v = regime.vix_view(closes, __import__("datetime").date(2026, 12, 18))
        self.assertEqual(v["band"], "calm")
        self.assertLess(v["vs_avg20_pct"], 0)

    def test_empty_raises(self):
        with self.assertRaises(regime.RegimeError):
            regime.vix_view([], __import__("datetime").date(2026, 12, 18))


class Classify(unittest.TestCase):
    def mk(self, trend, band, vs_avg20_pct=0.0, last=15.0):
        n = {"trend": trend, "vs_sma20_pct": 0, "vs_sma50_pct": 0}
        v = {"band": band, "last": last, "vs_avg20_pct": vs_avg20_pct}
        return n, v

    def test_uptrend_calm_is_favorable(self):
        n, v = self.mk("uptrend", "calm")
        regime_label, note = regime.classify(n, v)
        self.assertEqual(regime_label, "uptrend-calm")
        self.assertIn("built for", note)

    def test_uptrend_elevated_is_cautious(self):
        n, v = self.mk("uptrend", "elevated", vs_avg20_pct=20.0)
        regime_label, note = regime.classify(n, v)
        self.assertEqual(regime_label, "uptrend-volatile")
        self.assertIn("wider stop", note)

    def test_downtrend_stands_aside(self):
        n, v = self.mk("downtrend", "normal")
        regime_label, note = regime.classify(n, v)
        self.assertEqual(regime_label, "downtrend")
        self.assertIn("standing aside", note)

    def test_choppy(self):
        n, v = self.mk("choppy", "normal")
        regime_label, note = regime.classify(n, v)
        self.assertEqual(regime_label, "choppy")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_on_the_real_fixture(self):
        out_path = os.path.join(self.tmp.name, "regime.json")
        code, out, err = run(["check", "--offline-nifty", NIFTY_FIXTURE, "--offline-vix", VIX_FIXTURE,
                               "--now", "2026-12-18", "--write", out_path])
        self.assertEqual(code, 0, err)
        self.assertIn("Market regime as of 2026-12-18", out)
        self.assertIn("Regime:", out)
        self.assertIn("Education and tooling, not financial advice.", out)
        with open(out_path) as fh:
            report = json.load(fh)
        self.assertEqual(report["as_of"], "2026-12-18")
        self.assertIn(report["regime"], ("uptrend-calm", "uptrend-volatile", "downtrend", "choppy"))
        self.assertEqual(report["nifty50"]["bars"], report["india_vix"]["bars"])
        self.assertGreater(report["nifty50"]["bars"], 100)

    def test_json_mode_prints_json_only(self):
        code, out, err = run(["check", "--offline-nifty", NIFTY_FIXTURE, "--offline-vix", VIX_FIXTURE,
                               "--now", "2026-12-18", "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertIn("regime", doc)

    def test_default_write_path(self):
        cwd = os.getcwd()
        os.chdir(self.tmp.name)
        try:
            code, out, err = run(["check", "--offline-nifty", NIFTY_FIXTURE, "--offline-vix", VIX_FIXTURE,
                                   "--now", "2026-12-18", "--write"])
            self.assertEqual(code, 0, err)
            self.assertTrue(os.path.exists("trader-in/regime.json"))
        finally:
            os.chdir(cwd)

    def test_yahoo_error_json_is_a_plain_message(self):
        bad = os.path.join(self.tmp.name, "bad.json")
        with open(bad, "w") as fh:
            json.dump({"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found"}}}, fh)
        code, out, err = run(["check", "--offline-nifty", bad, "--offline-vix", VIX_FIXTURE])
        self.assertEqual(code, 1)
        self.assertIn("No data found", out)

    def test_not_json_is_a_plain_message(self):
        bad = os.path.join(self.tmp.name, "bad.json")
        with open(bad, "w") as fh:
            fh.write("not json")
        code, out, err = run(["check", "--offline-nifty", bad, "--offline-vix", VIX_FIXTURE])
        self.assertEqual(code, 1)
        self.assertIn("not JSON", out)


if __name__ == "__main__":
    unittest.main()
