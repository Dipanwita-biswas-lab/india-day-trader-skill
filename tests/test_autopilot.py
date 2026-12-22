import json
import os
import shutil
import unittest

from _load import load, FIX

ap = load("tools/autopilot", "autopilot")

RELIANCE = os.path.join(FIX, "shared", "RELIANCE-60d5m.json.gz")
NOW = "2026-10-19 09:50"
ROOT = ap.ROOT


def row(stop="or-low", target="2R", reward_risk=2.0, avg_R_net=0.3, p_green=0.5, p_target=0.3, p_stop=0.2,
        avg_R=0.4):
    return {"stop": stop, "target": target, "reward_risk": reward_risk, "stop_price": 100.0, "target_price": 120.0,
            "avg_R_net": avg_R_net, "avg_R": avg_R, "p_green": p_green, "p_target": p_target, "p_stop": p_stop}


class PickWinner(unittest.TestCase):
    """The ranking rule, tested without running any subprocess (see best_combo's docstring)."""

    def test_no_rows_is_no_plan(self):
        winner, note, cleared = ap.pick_winner([], 1.0, 0.0, 0.0)
        self.assertIsNone(winner)
        self.assertFalse(cleared)

    def test_highest_net_expectancy_wins_among_eligible(self):
        rows = [row(target="1R", reward_risk=1.0, avg_R_net=0.10), row(target="2R", reward_risk=2.0, avg_R_net=0.45),
                row(target="3R", reward_risk=3.0, avg_R_net=0.20)]
        winner, note, cleared = ap.pick_winner(rows, 1.0, 0.0, 0.0)
        self.assertTrue(cleared)
        self.assertEqual(winner["target"], "2R")
        self.assertIn("2R", note)
        self.assertIn("0.45R", note)

    def test_reward_risk_floor_excludes_a_cheaper_but_disallowed_combo(self):
        rows = [row(target="1R", reward_risk=0.5, avg_R_net=0.90), row(target="2R", reward_risk=2.0, avg_R_net=0.10)]
        winner, note, cleared = ap.pick_winner(rows, 1.0, 0.0, 0.0)
        self.assertTrue(cleared)
        self.assertEqual(winner["target"], "2R")  # the 0.90R combo is below min_reward_risk, so it can't win

    def test_negative_expectancy_does_not_clear_the_default_ev_floor(self):
        rows = [row(target="1.5R", reward_risk=1.5, avg_R_net=-0.21, p_green=0.41)]
        winner, note, cleared = ap.pick_winner(rows, 1.0, 0.0, 0.0)
        self.assertFalse(cleared)  # nothing cleared min_ev=0: this should never be called READY
        self.assertEqual(winner["target"], "1.5R")  # still returned as the least-bad option
        self.assertIn("not a trade to take", note)

    def test_win_probability_floor(self):
        rows = [row(target="1R", reward_risk=1.0, avg_R_net=0.5, p_green=0.2),
                row(target="2R", reward_risk=1.0, avg_R_net=0.3, p_green=0.6)]
        winner, note, cleared = ap.pick_winner(rows, 1.0, 0.4, 0.0)
        self.assertTrue(cleared)
        self.assertEqual(winner["target"], "2R")  # the 0.5R combo is below the 40% win-probability floor


class Describe(unittest.TestCase):
    def test_waiting_is_one_line(self):
        lines = ap.describe({"symbol": "TCS", "status": "waiting", "reason": "not there yet"})
        self.assertEqual(len(lines), 1)
        self.assertIn("TCS", lines[0])
        self.assertIn("not there yet", lines[0])

    def test_refused_shows_the_refusal(self):
        lines = ap.describe({"symbol": "TCS", "status": "refused", "reason": "reward:risk below minimum",
                             "why": "or-low/2R"})
        self.assertIn("TCS", lines[0])
        self.assertIn("reward:risk below minimum", lines[0])

    def test_marginal_says_not_recommended(self):
        result = {"symbol": "TCS", "status": "marginal", "why": "none cleared the floor",
                  "plan": {"entry": 100, "stop": 95, "target": 110, "reward_risk": 2.0},
                  "sizing": {"qty": 10, "max_loss": 50},
                  "candidates": [dict(row(), stop_price=95, target_price=110)]}
        lines = ap.describe(result)
        self.assertIn("MARGINAL", lines[0])
        self.assertTrue(any("Not recommended" in l for l in lines))

    def test_blocked_lists_the_risk_reasons(self):
        result = {"symbol": "TCS", "status": "blocked", "why": "or-low/2R",
                  "plan": {"entry": 100, "stop": 95, "target": 110, "reward_risk": 2.0},
                  "sizing": {"qty": 10, "max_loss": 50},
                  "candidates": [dict(row(), stop_price=95, target_price=110)],
                  "risk": {"results": [{"verdict": "BLOCK", "reasons": ["duplicate: a BUY TCS was already placed today"]}]}}
        lines = ap.describe(result)
        self.assertIn("BLOCKED", lines[0])
        self.assertTrue(any("duplicate" in l for l in lines))

    def test_ready_tells_you_to_approve_yourself(self):
        result = {"symbol": "TCS", "status": "ready", "why": "or-low/2R",
                  "plan": {"entry": 100, "stop": 95, "target": 110, "reward_risk": 2.0},
                  "sizing": {"qty": 10, "max_loss": 50},
                  "candidates": [dict(row(), stop_price=95, target_price=110)]}
        lines = ap.describe(result)
        self.assertIn("READY", lines[0])
        self.assertTrue(any("explicit yes" in l for l in lines))
        self.assertFalse(any("placed" in l and "Not recommended" in l for l in lines))


class RunOffline(unittest.TestCase):
    """End to end, fully offline, against the same RELIANCE fixture india-entry and
    india-timemachine already use, so this never touches the network."""

    def setUp(self):
        self.addCleanup(shutil.rmtree, os.path.join(ROOT, "trader-in", "_autopilot"), True)
        for p in ("plan.json", "plan-RELIANCE.json", "orders.json", "orders-RELIANCE.json"):
            self.addCleanup(lambda p=p: os.path.exists(os.path.join(ROOT, "trader-in", p))
                             and os.remove(os.path.join(ROOT, "trader-in", p)))

    def test_full_chain_never_touches_the_broker(self):
        # india-broker/ticket.py is the only script that can place an order; autopilot.py
        # must never shell out to it (the docstring mentioning it as the next manual step
        # is fine - only an actual call target would place an order).
        for name in ("ENTRY_PY", "EXIT_PY", "TIMEMACHINE_PY", "SIZE_PY", "CHECK_PY", "SCAN_PY"):
            self.assertNotIn("ticket", getattr(ap, name).lower())
        self.assertFalse(hasattr(ap, "TICKET_PY") or hasattr(ap, "BROKER_PY"))
        import io
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            code = ap.main(["run", "RELIANCE", "--buffer-pct", "10", "--offline", RELIANCE, "--now", NOW,
                            "--config", os.path.join("india-budget", "config.example.json"), "--json"])
        self.assertIn(code, (0, 1))

    def test_result_shape_matches_a_real_run(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            ap.main(["run", "RELIANCE", "--buffer-pct", "10", "--offline", RELIANCE, "--now", NOW,
                    "--config", os.path.join("india-budget", "config.example.json"), "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual(doc["symbol"], "RELIANCE")
        self.assertIn(doc["status"], ("ready", "marginal", "blocked"))
        self.assertEqual(len(doc["candidates"]), len(ap.DEFAULT_STOPS) * len(ap.DEFAULT_TARGETS))
        self.assertEqual(doc["plan"]["entry"], 1227.8)
        self.assertIn("qty", doc["sizing"])
        # the default EV floor (0) is not cleared by this real setup, so it must say MARGINAL, not READY
        self.assertEqual(doc["status"], "marginal")

    def test_atr_stops_are_in_the_default_search_and_price_differently_from_or_low_mid(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            ap.main(["run", "RELIANCE", "--buffer-pct", "10", "--offline", RELIANCE, "--now", NOW,
                    "--config", os.path.join("india-budget", "config.example.json"), "--json"])
        doc = json.loads(out.getvalue())
        stops = {c["stop"]: c["stop_price"] for c in doc["candidates"]}
        self.assertEqual(set(stops), {"or-low", "or-mid", "atr:1.5", "atr:2.0"})
        # a tighter ATR multiple sits closer to the entry than a wider one, and neither
        # matches the opening-range-based stops it is meant to compete against
        self.assertGreater(stops["atr:1.5"], stops["atr:2.0"])
        self.assertNotIn(stops["atr:1.5"], (stops["or-low"], stops["or-mid"]))

    def test_a_setup_that_never_triggers_is_reported_without_running_the_rest_of_the_chain(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            ap.main(["run", "RELIANCE", "--buffer-pct", "40", "--offline", RELIANCE, "--now", NOW,
                    "--config", os.path.join("india-budget", "config.example.json"), "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual(doc["status"], "waiting")
        self.assertNotIn("plan", doc)


if __name__ == "__main__":
    unittest.main()
