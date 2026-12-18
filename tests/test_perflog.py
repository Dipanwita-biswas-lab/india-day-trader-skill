import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load

perflog = load("tools/perflog", "perf_log")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = perflog.main(argv)
    return code, out.getvalue(), err.getvalue()


class Record(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "performance.json")
        self.common = ["--log", self.log, "--plan-dir", self.tmp.name, "--orders-dir", self.tmp.name]

    def tearDown(self):
        self.tmp.cleanup()

    def test_gross_only_when_no_charges_known(self):
        code, out, err = run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        self.assertEqual(code, 0)
        self.assertIn("gross (charges unknown)", out)
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pnl_gross_inr"], 100.0)
        self.assertIsNone(rows[0]["pnl_net_inr"])
        self.assertIsNone(rows[0]["charges_inr"])

    def test_explicit_charges_give_net(self):
        code, out, err = run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", "--charges", "15", *self.common,
        ])
        self.assertEqual(code, 0)
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["pnl_net_inr"], 85.0)   # 10*(110-100) - 15
        self.assertFalse(rows[0]["charges_estimated"])

    def test_charges_looked_up_from_orders_file(self):
        orders_path = os.path.join(self.tmp.name, "orders-FOO.json")
        with open(orders_path, "w") as fh:
            json.dump({"orders": [{"tradingsymbol": "FOO", "plan": {"charges": 12.5}}]}, fh)
        code, out, err = run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        self.assertEqual(code, 0)
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["pnl_net_inr"], 87.5)   # 100 - 12.5
        self.assertTrue(rows[0]["charges_estimated"])

    def test_r_multiple_from_plan_file(self):
        plan_path = os.path.join(self.tmp.name, "plan-FOO.json")
        with open(plan_path, "w") as fh:
            json.dump({"risk_per_share": 5.0}, fh)
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["r_multiple"], 2.0)  # (110-100)/5

    def test_duplicate_record_is_skipped_not_double_counted(self):
        args = [
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ]
        run(args)
        code, out, err = run(args)
        self.assertEqual(code, 0)
        self.assertIn("skipped", out)
        with open(self.log) as fh:
            self.assertEqual(len(json.load(fh)), 1)

    def test_rejects_non_positive_qty(self):
        code, out, err = run([
            "record", "--symbol", "FOO", "--qty", "0", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(self.log))

    def test_rejects_non_positive_price(self):
        code, out, err = run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "0", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        self.assertNotEqual(code, 0)

    def test_setup_looked_up_from_plan_file(self):
        plan_path = os.path.join(self.tmp.name, "plan-FOO.json")
        with open(plan_path, "w") as fh:
            json.dump({"risk_per_share": 5.0, "setup": "bull_flag"}, fh)
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["setup"], "bull_flag")

    def test_explicit_setup_overrides_plan_file(self):
        plan_path = os.path.join(self.tmp.name, "plan-FOO.json")
        with open(plan_path, "w") as fh:
            json.dump({"risk_per_share": 5.0, "setup": "orb"}, fh)
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", "--setup", "manual", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["setup"], "manual")

    def test_no_setup_on_file_is_none(self):
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertIsNone(rows[0]["setup"])

    def test_r_multiple_net_uses_charges(self):
        plan_path = os.path.join(self.tmp.name, "plan-FOO.json")
        with open(plan_path, "w") as fh:
            json.dump({"risk_per_share": 5.0}, fh)
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", "--charges", "10", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        # gross R: (110-100)/5 = 2.0; net pnl = 100-10 = 90, risk amount = 5*10=50 -> 1.8R
        self.assertEqual(rows[0]["r_multiple"], 2.0)
        self.assertEqual(rows[0]["r_multiple_net"], 1.8)

    def test_r_multiple_net_is_none_without_charges(self):
        plan_path = os.path.join(self.tmp.name, "plan-FOO.json")
        with open(plan_path, "w") as fh:
            json.dump({"risk_per_share": 5.0}, fh)
        run([
            "record", "--symbol", "FOO", "--qty", "10", "--entry", "100", "--exit", "110",
            "--reason", "target", "--date", "2026-12-18", *self.common,
        ])
        with open(self.log) as fh:
            rows = json.load(fh)
        self.assertIsNone(rows[0]["r_multiple_net"])


class Summary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "performance.json")
        self.common = ["--log", self.log, "--plan-dir", self.tmp.name, "--orders-dir", self.tmp.name]

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_trades_yet(self):
        code, out, err = run(["summary", "--log", self.log])
        self.assertEqual(code, 0)
        self.assertIn("No trades logged yet", out)

    def test_mixed_gross_and_net_rows_note_which(self):
        run(["record", "--symbol", "WIN", "--qty", "10", "--entry", "100", "--exit", "120",
             "--reason", "target", "--date", "2026-12-18", "--charges", "5", *self.common])
        run(["record", "--symbol", "LOSS", "--qty", "10", "--entry", "100", "--exit", "90",
             "--reason", "stop", "--date", "2026-12-18", *self.common])  # no charges known -> gross
        code, out, err = run(["summary", "--log", self.log])
        self.assertEqual(code, 0)
        self.assertIn("1 of 2 trade(s) had no charges estimate", out)
        # net 195 (WIN) + gross -100 (LOSS) = 95
        self.assertIn("+95.0", out)
        self.assertIn("1W / 1L", out)

    def test_running_total_across_days(self):
        run(["record", "--symbol", "A", "--qty", "1", "--entry", "100", "--exit", "110",
             "--reason", "target", "--date", "2026-12-17", "--charges", "0", *self.common])
        run(["record", "--symbol", "B", "--qty", "1", "--entry", "100", "--exit", "95",
             "--reason", "stop", "--date", "2026-12-18", "--charges", "0", *self.common])
        code, out, err = run(["summary", "--log", self.log])
        self.assertIn("2026-12-17: 1 trade(s), +10", out)
        self.assertIn("2026-12-18: 1 trade(s), -5.0 -> running total +5.0", out)

    def test_expectancy_matches_avg_win_loss_formula(self):
        # win 10 @ qty 1 (+100), loss 10 @ qty 1 (-40): win 50%, avg win 100, avg loss -40
        # expectancy = 0.5*100 + 0.5*(-40) = 30
        run(["record", "--symbol", "W", "--qty", "1", "--entry", "100", "--exit", "200",
             "--reason", "target", "--date", "2026-12-18", "--charges", "0", *self.common])
        run(["record", "--symbol", "L", "--qty", "1", "--entry", "100", "--exit", "60",
             "--reason", "stop", "--date", "2026-12-18", "--charges", "0", *self.common])
        code, out, err = run(["summary", "--log", self.log, "--json"])
        data = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(data["expectancy_inr"], 30.0)
        self.assertEqual(data["expectancy_inr"], data["avg_pnl"])

    def test_breakdown_by_setup(self):
        plan_a = os.path.join(self.tmp.name, "plan-A.json")
        plan_b = os.path.join(self.tmp.name, "plan-B.json")
        with open(plan_a, "w") as fh:
            json.dump({"risk_per_share": 10.0, "setup": "orb"}, fh)
        with open(plan_b, "w") as fh:
            json.dump({"risk_per_share": 10.0, "setup": "bull_flag"}, fh)
        run(["record", "--symbol", "A", "--qty", "1", "--entry", "100", "--exit", "120",
             "--reason", "target", "--date", "2026-12-18", "--charges", "0", *self.common])
        run(["record", "--symbol", "B", "--qty", "1", "--entry", "100", "--exit", "90",
             "--reason", "stop", "--date", "2026-12-18", "--charges", "0", *self.common])
        code, out, err = run(["summary", "--log", self.log, "--json"])
        self.assertIn("By setup:", out)
        self.assertIn("orb: 1 trade(s)", out)
        self.assertIn("bull_flag: 1 trade(s)", out)
        data = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(data["by_setup"]["orb"]["total_pnl"], 20.0)
        self.assertEqual(data["by_setup"]["bull_flag"]["total_pnl"], -10.0)

    def test_no_setup_breakdown_section_when_all_unknown(self):
        run(["record", "--symbol", "A", "--qty", "1", "--entry", "100", "--exit", "110",
             "--reason", "target", "--date", "2026-12-18", "--charges", "0", *self.common])
        code, out, err = run(["summary", "--log", self.log])
        self.assertNotIn("By setup:", out)


class Chart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "performance.json")
        self.out = os.path.join(self.tmp.name, "equity.html")
        self.common = ["--log", self.log, "--plan-dir", self.tmp.name, "--orders-dir", self.tmp.name]

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_trades_yet(self):
        code, out, err = run(["chart", "--log", self.log, "--out", self.out])
        self.assertEqual(code, 0)
        self.assertIn("No trades logged yet", out)
        self.assertFalse(os.path.exists(self.out))

    def test_writes_html_file_with_cumulative_total(self):
        run(["record", "--symbol", "A", "--qty", "1", "--entry", "100", "--exit", "110",
             "--reason", "target", "--date", "2026-12-17", "--charges", "0", *self.common])
        run(["record", "--symbol", "B", "--qty", "1", "--entry", "100", "--exit", "95",
             "--reason", "stop", "--date", "2026-12-18", "--charges", "0", *self.common])
        code, out, err = run(["chart", "--log", self.log, "--out", self.out])
        self.assertEqual(code, 0)
        self.assertIn("total +5.0", out)
        self.assertTrue(os.path.exists(self.out))
        with open(self.out) as fh:
            html = fh.read()
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("<svg", html)
        self.assertIn("+5.0", html)  # final total in the caption


if __name__ == "__main__":
    unittest.main()
