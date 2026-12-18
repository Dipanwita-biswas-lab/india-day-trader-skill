import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load

dr = load("tools/dailyreview", "daily_review")

TODAY = "2026-10-19"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = dr.main(argv)
    return code, out.getvalue(), err.getvalue()


def trade(sym, day=TODAY, pnl_net=None, pnl_gross=None, r=None, r_net=None):
    return {"date": day, "symbol": sym, "pnl_net_inr": pnl_net, "pnl_gross_inr": pnl_gross,
            "r_multiple": r, "r_multiple_net": r_net}


class TodayIst(unittest.TestCase):
    def test_fixed_offset_from_utc(self):
        import datetime
        now = datetime.datetime(2026, 10, 19, 19, 0, 0, tzinfo=datetime.timezone.utc)  # 00:30 IST next day
        self.assertEqual(dr.today_ist(now), "2026-10-20")

    def test_naive_utc_is_assumed(self):
        import datetime
        now = datetime.datetime(2026, 10, 19, 4, 0, 0)
        self.assertEqual(dr.today_ist(now), "2026-10-19")


class LoadHelpers(unittest.TestCase):
    def test_load_list_missing_is_empty(self):
        self.assertEqual(dr.load_list("/no/such/file.json"), [])

    def test_load_dict_missing_is_none(self):
        self.assertIsNone(dr.load_dict("/no/such/file.json"))

    def test_load_list_rejects_a_dict(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f.json")
            with open(p, "w") as fh:
                json.dump({"not": "a list"}, fh)
            self.assertEqual(dr.load_list(p), [])

    def test_load_dict_rejects_a_list(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f.json")
            with open(p, "w") as fh:
                json.dump([1, 2], fh)
            self.assertIsNone(dr.load_dict(p))

    def test_bad_json_is_tolerated(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f.json")
            with open(p, "w") as fh:
                fh.write("not json")
            self.assertEqual(dr.load_list(p), [])
            self.assertIsNone(dr.load_dict(p))


class TradeSummary(unittest.TestCase):
    def test_no_trades(self):
        s = dr.trade_summary([])
        self.assertEqual(s["trades"], 0)
        self.assertEqual(s["consecutive_losses"], 0)

    def test_counts_and_total(self):
        rows = [trade("A", pnl_net=-100.0), trade("B", pnl_net=200.0), trade("C", pnl_net=0.0)]
        s = dr.trade_summary(rows)
        self.assertEqual((s["trades"], s["wins"], s["losses"], s["flat"]), (3, 1, 1, 1))
        self.assertEqual(s["total_pnl"], 100.0)
        self.assertEqual(s["symbols"], ["A", "B", "C"])

    def test_net_preferred_over_gross(self):
        rows = [trade("A", pnl_net=-50.0, pnl_gross=-999.0)]
        self.assertEqual(dr.trade_summary(rows)["total_pnl"], -50.0)

    def test_gross_only_count(self):
        rows = [trade("A", pnl_net=None, pnl_gross=-50.0), trade("B", pnl_net=10.0, pnl_gross=10.0)]
        s = dr.trade_summary(rows)
        self.assertEqual(s["gross_only"], 1)
        self.assertEqual(s["total_pnl"], -40.0)

    def test_avg_r_prefers_net(self):
        rows = [trade("A", pnl_net=-50.0, r=-1.0, r_net=-1.2), trade("B", pnl_net=50.0, r=1.0, r_net=None)]
        s = dr.trade_summary(rows)
        self.assertEqual(s["avg_r"], round((-1.2 + 1.0) / 2, 2))

    def test_consecutive_losses_trailing(self):
        rows = [trade("A", pnl_net=1.0), trade("B", pnl_net=-1.0), trade("C", pnl_net=-1.0)]
        self.assertEqual(dr.trade_summary(rows)["consecutive_losses"], 2)

    def test_consecutive_losses_reset_by_a_flat_trade(self):
        rows = [trade("A", pnl_net=-1.0), trade("B", pnl_net=0.0), trade("C", pnl_net=-1.0)]
        self.assertEqual(dr.trade_summary(rows)["consecutive_losses"], 1)


class TodayTrades(unittest.TestCase):
    def test_filters_by_date(self):
        rows = [trade("A", day="2026-10-18"), trade("B", day=TODAY)]
        self.assertEqual([r["symbol"] for r in dr.today_trades(rows, TODAY)], ["B"])


class RegimeSnapshot(unittest.TestCase):
    def test_missing(self):
        self.assertEqual(dr.regime_snapshot(None, TODAY), {"available": False})

    def test_fresh(self):
        doc = {"as_of": TODAY, "regime": "choppy", "note": "n/a"}
        s = dr.regime_snapshot(doc, TODAY)
        self.assertEqual((s["available"], s["stale"], s["regime"]), (True, False, "choppy"))

    def test_stale(self):
        doc = {"as_of": "2026-10-01", "regime": "uptrend-calm", "note": "n/a"}
        s = dr.regime_snapshot(doc, TODAY)
        self.assertTrue(s["stale"])


class OrdersToday(unittest.TestCase):
    def test_counts_entries_and_exits_only_from_today_placed(self):
        state = {"orders": [
            {"status": "placed", "date": TODAY, "symbol": "A", "side": "buy"},
            {"status": "placed", "date": TODAY, "symbol": "B", "side": "sell"},
            {"status": "declined", "date": TODAY, "symbol": "C", "side": "buy"},
            {"status": "placed", "date": "2026-10-18", "symbol": "D", "side": "buy"},
        ]}
        o = dr.orders_today(state, TODAY)
        self.assertEqual((o["placed"], o["entries"], o["exits"]), (2, 1, 1))
        self.assertEqual(o["symbols"], ["A", "B"])

    def test_missing_state(self):
        self.assertEqual(dr.orders_today(None, TODAY), {"placed": 0, "entries": 0, "exits": 0, "symbols": []})


class RiskSnapshot(unittest.TestCase):
    def test_missing(self):
        self.assertEqual(dr.risk_snapshot(None, TODAY), {"available": False})

    def test_from_another_day(self):
        self.assertEqual(dr.risk_snapshot({"date": "2026-10-18"}, TODAY), {"available": False})

    def test_today_with_a_block(self):
        doc = {"date": TODAY, "now_ist": "2026-10-19 09:50", "pass": 1, "block": 1,
               "results": [{"symbol": "X", "verdict": "BLOCK", "reasons": ["r1", "r2"]},
                           {"symbol": "Y", "verdict": "PASS", "reasons": []}]}
        s = dr.risk_snapshot(doc, TODAY)
        self.assertEqual((s["available"], s["pass"], s["block"]), (True, 1, 1))
        self.assertEqual(s["blocked"], [{"symbol": "X", "reasons": ["r1", "r2"]}])


class Cli(unittest.TestCase):
    def setup_files(self, d):
        perf = os.path.join(d, "performance.json")
        with open(perf, "w", encoding="utf-8") as fh:
            json.dump([trade("TCS", pnl_net=-431.53, pnl_gross=-400.0, r=-1.07, r_net=-1.15),
                       trade("INFY", pnl_net=None, pnl_gross=-300.0)], fh)
        regime = os.path.join(d, "regime.json")
        with open(regime, "w", encoding="utf-8") as fh:
            json.dump({"as_of": TODAY, "regime": "choppy", "note": "note text"}, fh)
        broker = os.path.join(d, "broker.json")
        with open(broker, "w", encoding="utf-8") as fh:
            json.dump({"orders": [{"status": "placed", "date": TODAY, "symbol": "TCS", "side": "buy"},
                                   {"status": "placed", "date": TODAY, "symbol": "HDFCBANK", "side": "buy"}]}, fh)
        risk = os.path.join(d, "risk.json")
        with open(risk, "w", encoding="utf-8") as fh:
            json.dump({"date": TODAY, "now_ist": "2026-10-19 09:50", "pass": 1, "block": 1,
                       "results": [{"symbol": "HDFCBANK", "verdict": "BLOCK",
                                    "reasons": ["losing streak: 2 loss(es) in a row today"]}]}, fh)
        return perf, regime, broker, risk

    def test_run_prints_every_section(self):
        with tempfile.TemporaryDirectory() as d:
            perf, regime, broker, risk = self.setup_files(d)
            code, text, err = run(["run", "--date", TODAY, "--performance-log", perf, "--regime-log", regime,
                                   "--broker-state", broker, "--risk-log", risk])
            self.assertEqual(code, 0)
            self.assertIn("Trades closed today: 2 (0W/2L/0 flat), net P&L -731.53", text)
            self.assertIn("1 of these had no charges estimate on file", text)
            self.assertIn("Consecutive losses right now: 2", text)
            self.assertIn("Market regime: choppy", text)
            self.assertIn("note text", text)
            self.assertIn("Orders placed today (india-broker): 2 (2 entries, 0 exits)", text)
            self.assertIn("Last risk check (2026-10-19 09:50 IST): 1 passed, 1 blocked", text)
            self.assertIn("BLOCK HDFCBANK: losing streak: 2 loss(es) in a row today", text)
            self.assertNotIn('"date"', text)   # no --json: no JSON line

    def test_run_with_nothing_on_file(self):
        with tempfile.TemporaryDirectory() as d:
            none = os.path.join(d, "none.json")
            code, text, err = run(["run", "--date", TODAY, "--performance-log", none, "--regime-log", none,
                                   "--broker-state", none, "--risk-log", none])
            self.assertEqual(code, 0)
            self.assertIn("No trades closed today yet", text)
            self.assertIn("Market regime: not available", text)
            self.assertIn("No orders placed today yet", text)
            self.assertIn("india-risk: no check recorded today", text)

    def test_write_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            perf, regime, broker, risk = self.setup_files(d)
            out = os.path.join(d, "daily-review.json")
            code, text, err = run(["run", "--date", TODAY, "--performance-log", perf, "--regime-log", regime,
                                   "--broker-state", broker, "--risk-log", risk, "--write", out, "--json"])
            self.assertEqual(code, 0)
            self.assertIn("Wrote %s." % out, text)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual(doc["date"], TODAY)
            self.assertEqual(doc["trades"]["trades"], 2)
            last_line = [l for l in text.splitlines() if l.startswith("{")][-1]
            self.assertEqual(json.loads(last_line)["date"], TODAY)

    def test_default_write_path(self):
        with tempfile.TemporaryDirectory() as d:
            perf, regime, broker, risk = self.setup_files(d)
            out_default = os.path.join(d, "trader-in", "daily-review.json")
            cwd = os.getcwd()
            os.chdir(d)
            try:
                code, text, err = run(["run", "--date", TODAY, "--performance-log", perf,
                                       "--regime-log", regime, "--broker-state", broker,
                                       "--risk-log", risk, "--write"])
            finally:
                os.chdir(cwd)
            self.assertEqual(code, 0)
            self.assertTrue(os.path.exists(out_default))


if __name__ == "__main__":
    unittest.main()
