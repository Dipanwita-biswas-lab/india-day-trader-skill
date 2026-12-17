"""india-orb tests. Offline only, no network. Fixtures (all SYNTHETIC, not market data):

tests/fixtures/india-orb/nifty-1m-breakout_time_exit.json   a bullish breakout that drifts up and
                         never hits its stop: exits on time at 15:15.
tests/fixtures/india-orb/nifty-1m-breakout_stop_hit.json    the same breakout, then a crash through
                         the stop-loss at 09:48.
tests/fixtures/india-orb/nifty-1m-no_breakout.json          stays inside both lines all day: no trade.
tests/fixtures/india-orb/chain-24050.json                   a Dhan-shaped option-chain answer with the
                         24000 and 24050 strikes.
tests/fixtures/india-orb/expiry-list.json                   a Dhan-shaped expiry list.
tests/fixtures/india-orb/ltp-24050ce.json                   a Dhan-shaped LTP answer for one option.
tests/fixtures/india-orb/kite-like-5bars.json                a Kite-like list-of-candles shape (5 bars).

All three candle fixtures use Dhan's columnar shape ({"data": {"open": [...], ...}}).
"""

import copy
import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, FIX, ROOT

orb = load("india-orb", "orb")

ODIR = os.path.join(FIX, "india-orb")
TIME_EXIT = os.path.join(ODIR, "nifty-1m-breakout_time_exit.json")
STOP_HIT = os.path.join(ODIR, "nifty-1m-breakout_stop_hit.json")
NO_BREAKOUT = os.path.join(ODIR, "nifty-1m-no_breakout.json")
CHAIN = os.path.join(ODIR, "chain-24050.json")
EXPIRY = os.path.join(ODIR, "expiry-list.json")
LTP = os.path.join(ODIR, "ltp-24050ce.json")
KITE_LIKE = os.path.join(ODIR, "kite-like-5bars.json")
DAY = datetime.date(2026, 10, 19)


def now(text):
    return orb.parse_now(text)


def bars_of(path):
    with open(path) as fh:
        return orb.broker_candles(json.load(fh))


def cfg(**over):
    c = dict(orb.DEFAULT_CONFIG)
    c.update(over)
    return c


def ev(path, when, **kw):
    return orb.evaluate(bars_of(path), now(when), cfg(**kw))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = orb.main(argv)
    return code, out.getvalue(), err.getvalue()


class BrokerCandleShapes(unittest.TestCase):
    def test_dhan_columnar_shape(self):
        bars = bars_of(TIME_EXIT)
        self.assertEqual(len(bars), 375)
        self.assertEqual(bars[0]["c"], 23990.0)
        self.assertTrue(all({"t", "o", "h", "l", "c", "v"} <= set(b) for b in bars))

    def test_kite_like_list_shape(self):
        with open(KITE_LIKE) as fh:
            bars = orb.broker_candles(json.load(fh))
        self.assertEqual(len(bars), 5)
        self.assertEqual(bars[0]["c"], 23990.0)

    def test_unrecognised_shape_is_none(self):
        self.assertIsNone(orb.broker_candles({"nonsense": True}))
        self.assertIsNone(orb.broker_candles([1, 2, 3]))


class BrokerOption(unittest.TestCase):
    def test_finds_the_strike_and_type(self):
        found = orb.broker_option(CHAIN, 24050, "CE")
        self.assertEqual(found["security_id"], "49081")
        self.assertEqual(found["ltp"], 142.35)
        self.assertEqual(found["trading_symbol"], "NIFTY-Oct2026-24050-CE")

    def test_pe_is_a_different_leg(self):
        found = orb.broker_option(CHAIN, 24050, "PE")
        self.assertEqual(found["security_id"], "49086")

    def test_missing_strike_is_none(self):
        self.assertIsNone(orb.broker_option(CHAIN, 25000, "CE"))

    def test_expiry_list(self):
        self.assertEqual(orb.broker_expiry_list(EXPIRY), ["2026-10-20", "2026-10-27", "2026-11-03"])

    def test_ltp(self):
        self.assertEqual(orb.broker_ltp(LTP), 210.8)


class Symbols(unittest.TestCase):
    def test_known_indices_map_to_their_yahoo_ticker(self):
        self.assertEqual(orb.yahoo_symbol("NIFTY"), "%5ENSEI")
        self.assertEqual(orb.yahoo_symbol("banknifty"), "%5ENSEBANK")

    def test_any_other_symbol_is_an_nse_equity(self):
        self.assertEqual(orb.yahoo_symbol("FIVESTAR"), "FIVESTAR.NS")
        self.assertEqual(orb.yahoo_symbol("fivestar"), "FIVESTAR.NS")

    def test_day_path_keeps_the_original_name_for_nifty(self):
        self.assertEqual(orb.day_path(DAY), os.path.join(orb.DAY_DIR, "day-2026-10-19.json"))
        self.assertEqual(orb.day_path(DAY, "NIFTY"), orb.day_path(DAY))

    def test_day_path_suffixes_any_other_symbol(self):
        self.assertEqual(orb.day_path(DAY, "FIVESTAR"),
                          os.path.join(orb.DAY_DIR, "day-FIVESTAR-2026-10-19.json"))

    def test_already_logged_is_scoped_per_symbol(self):
        d = tempfile.mkdtemp()
        cwd = os.getcwd()
        try:
            os.chdir(d)
            orb.write_json(orb.TRADES_PATH, [{"date": "2026-10-19", "underlying": "FIVESTAR"}])
            self.assertTrue(orb.already_logged(DAY, "FIVESTAR"))
            self.assertFalse(orb.already_logged(DAY, "NIFTY"))
        finally:
            os.chdir(cwd)
            shutil.rmtree(d)

    def test_an_older_trade_with_no_underlying_field_counts_as_nifty(self):
        d = tempfile.mkdtemp()
        cwd = os.getcwd()
        try:
            os.chdir(d)
            orb.write_json(orb.TRADES_PATH, [{"date": "2026-10-19"}])
            self.assertTrue(orb.already_logged(DAY, "NIFTY"))
            self.assertFalse(orb.already_logged(DAY, "FIVESTAR"))
        finally:
            os.chdir(cwd)
            shutil.rmtree(d)

    def test_expiry_guess_warns_about_monthly_expiry_for_a_stock(self):
        exp, src = orb.resolve_expiry(cfg(expiry_mode="this_week", underlying="FIVESTAR"), DAY, None)
        self.assertIn("monthly", src.lower())
        exp2, src2 = orb.resolve_expiry(cfg(expiry_mode="this_week", underlying="NIFTY"), DAY, None)
        self.assertNotIn("monthly", src2.lower())


class AtmAndExpiry(unittest.TestCase):
    def test_atm_rounds_to_the_step(self):
        self.assertEqual(orb.atm_strike(24034, 50), 24050)
        self.assertEqual(orb.atm_strike(24024, 50), 24000)

    def test_expiry_prefers_the_broker_file(self):
        exp, src = orb.resolve_expiry(cfg(expiry_mode="this_week"), DAY, EXPIRY)
        self.assertEqual(exp, "2026-10-20")
        self.assertIn("broker", src)
        exp2, _ = orb.resolve_expiry(cfg(expiry_mode="next_week"), DAY, EXPIRY)
        self.assertEqual(exp2, "2026-10-27")

    def test_expiry_falls_back_to_a_weekday_guess(self):
        exp, src = orb.resolve_expiry(cfg(expiry_mode="this_week", expiry_weekday=1), DAY, None)
        self.assertEqual(exp, "2026-10-20")   # 2026-10-19 is a Monday; weekday 1 (Tuesday) is the next day
        self.assertIn("guess", src)


class Evaluate(unittest.TestCase):
    def test_range_building_before_09_45(self):
        r = ev(TIME_EXIT, "2026-10-19 09:30")
        self.assertEqual(r["status"], "range-building")

    def test_weekend_is_market_closed(self):
        r = ev(TIME_EXIT, "2026-10-24 09:50")
        self.assertEqual(r["status"], "market-closed")
        self.assertIn("weekend", r["reason"])

    def test_nse_holiday_is_market_closed(self):
        r = ev(TIME_EXIT, "2026-10-20 09:50")
        self.assertEqual(r["status"], "market-closed")
        self.assertIn("Dussehra", r["reason"])

    def test_opening_range_and_lines(self):
        r = ev(TIME_EXIT, "2026-10-19 09:50")
        self.assertEqual(r["range"]["high"], 24012.0)
        self.assertEqual(r["range"]["low"], 23988.0)
        self.assertEqual(r["buy_line"], 24021.6)
        self.assertEqual(r["sell_line"], 23978.4)

    def test_bullish_signal_and_next_bar_entry(self):
        r = ev(TIME_EXIT, "2026-10-19 09:50")
        self.assertEqual(r["status"], "buy")
        self.assertEqual(r["signal"]["side"], "bullish")
        self.assertEqual(r["signal"]["bar_start"], "09:45")
        self.assertEqual(r["entry"]["time"], "09:46")
        self.assertEqual(r["entry"]["index_price"], 24050.0)

    def test_stop_loss_is_the_range_edge_by_default(self):
        r = ev(TIME_EXIT, "2026-10-19 09:50")
        self.assertEqual(r["stop_loss_mode"], "range_edge")
        self.assertEqual(r["stop_loss_index"], r["range"]["low"])   # a buy's stop is the range low

    def test_opposite_line_mode(self):
        r = ev(TIME_EXIT, "2026-10-19 09:50", stop_loss_mode="opposite_line")
        self.assertEqual(r["stop_loss_index"], r["sell_line"])

    def test_signal_without_the_next_bar_yet(self):
        # the 09:45 bar (index 30) is the signal bar; at 09:51 only that bar has closed
        r = ev(TIME_EXIT, "2026-10-19 09:46")
        self.assertEqual(r["status"], "signal-buy")
        self.assertIsNone(r["entry"])

    def test_runs_to_time_exit(self):
        r = ev(TIME_EXIT, "2026-10-19 15:16")
        self.assertEqual(r["status"], "exited")
        self.assertEqual(r["exit"]["reason"], "exit_time")
        self.assertEqual(r["exit"]["time"], "15:15")

    def test_stops_out(self):
        r = ev(STOP_HIT, "2026-10-19 09:55")
        self.assertEqual(r["status"], "stopped-out")
        self.assertEqual(r["exit"]["reason"], "stop_loss")
        self.assertEqual(r["exit"]["index_price"], r["range"]["low"])

    def test_no_breakout_is_done_no_trade_by_1500(self):
        r = ev(NO_BREAKOUT, "2026-10-19 15:05")
        self.assertEqual(r["status"], "done-no-trade")

    def test_no_breakout_still_range_ready_before_cutoff(self):
        r = ev(NO_BREAKOUT, "2026-10-19 11:00")
        self.assertEqual(r["status"], "range-ready")


class Config(unittest.TestCase):
    def test_defaults_validate(self):
        orb.validate_config(dict(orb.DEFAULT_CONFIG))

    def test_no_new_trade_after_must_not_be_after_exit_time(self):
        with self.assertRaises(orb.OrbError):
            orb.validate_config(cfg(exit_time="14:00", no_new_trade_after="15:00"))

    def test_bad_stop_loss_mode(self):
        with self.assertRaises(orb.OrbError):
            orb.validate_config(cfg(stop_loss_mode="nope"))

    def test_bad_expiry_mode(self):
        with self.assertRaises(orb.OrbError):
            orb.validate_config(cfg(expiry_mode="nope"))

    def test_negative_buffer_is_rejected(self):
        with self.assertRaises(orb.OrbError):
            orb.validate_config(cfg(buffer_pct=-5))

    def test_empty_underlying_is_rejected(self):
        with self.assertRaises(orb.OrbError):
            orb.validate_config(cfg(underlying="  "))


class PnL(unittest.TestCase):
    def test_bullish_pnl_points_and_amount(self):
        p = orb.pnl(142.35, 210.80, 24050.0, 24224.50, "bullish", 1, 75, 1.5)
        self.assertEqual(p["index_points_gross"], 174.5)
        self.assertEqual(p["index_points_net_of_cost"], 173.0)
        self.assertEqual(p["option_points"], 68.45)
        self.assertEqual(p["qty"], 75)
        self.assertEqual(p["amount"], 5133.75)

    def test_bearish_points_flip_direction(self):
        p = orb.pnl(100.0, 150.0, 24000.0, 23900.0, "bearish", 1, 75, 1.5)
        self.assertEqual(p["index_points_gross"], 100.0)   # index fell 100, which is the win for a put

    def test_no_lot_size_means_no_amount(self):
        p = orb.pnl(142.35, 210.80, 24050.0, 24224.50, "bullish", 1, None, 1.5)
        self.assertIsNone(p["qty"])
        self.assertIsNone(p["amount"])


class Decide(unittest.TestCase):
    """decide() end to end: evaluate() plus the option leg, fills and P&L, without touching the CLI."""

    def test_paper_mode_autofills_both_legs_with_a_premium(self):
        c = cfg(lot_size=75)
        e = ev(TIME_EXIT, "2026-10-19 15:16")
        day_doc = {"fills": {}}
        view, ticket = orb.decide(e, day_doc, c, DAY, premium=150.0)
        self.assertIsNone(ticket)
        self.assertEqual(view["entry_fill"]["status"], "paper-filled")
        self.assertEqual(view["exit_fill"]["status"], "paper-filled")
        self.assertIn("pnl", view)
        self.assertEqual(view["option"]["type"], "CE")
        self.assertEqual(view["option"]["strike"], 24050)

    def test_live_mode_proposes_a_ticket_and_waits(self):
        c = cfg(paper=False)
        e = ev(TIME_EXIT, "2026-10-19 09:50")   # entry known, no exit yet
        day_doc = {"fills": {}}
        view, ticket = orb.decide(e, day_doc, c, DAY, chain_file=CHAIN)
        self.assertIsNone(view.get("entry_fill"))
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket["leg"], "entry")
        self.assertEqual(ticket["order"]["transactionType"], "BUY")
        self.assertEqual(ticket["order"]["securityId"], "49081")

    def test_no_price_source_leaves_it_pending(self):
        c = cfg()
        e = ev(TIME_EXIT, "2026-10-19 09:50")
        day_doc = {"fills": {}}
        view, ticket = orb.decide(e, day_doc, c, DAY)
        self.assertIsNone(ticket)
        self.assertIsNone(view.get("entry_fill"))
        self.assertIn("no option price yet", view["note"])


class Cli(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.d)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def test_check_write_then_trades_and_dashboard(self):
        code, out, err = run(["config", "set", "--lot-size", "75"])
        self.assertEqual(code, 0)
        code, out, err = run(["check", "--broker-bars", TIME_EXIT, "--now", "2026-10-19 09:50", "--no-fetch",
                              "--write", "--premium", "142.35"])
        self.assertEqual(code, 0)
        self.assertIn("BUY", out)
        self.assertTrue(os.path.exists("trader-in/orb/day-2026-10-19.json"))
        code, out, err = run(["check", "--broker-bars", TIME_EXIT, "--now", "2026-10-19 15:16", "--no-fetch",
                              "--write", "--premium", "210.80"])
        self.assertEqual(code, 0)
        self.assertIn("EXITED", out)
        self.assertIn("5,133.75", out)
        code, out, err = run(["trades", "--now", "2026-10-19 15:16"])
        self.assertEqual(code, 0)
        self.assertIn("5,133.75", out)
        # running check again must not double-log the one trade a day
        run(["check", "--broker-bars", TIME_EXIT, "--now", "2026-10-19 15:20", "--no-fetch", "--write",
             "--premium", "210.80"])
        with open("trader-in/orb/trades.json") as fh:
            self.assertEqual(len(json.load(fh)), 1)
        code, out, err = run(["dashboard", "--now", "2026-10-19 15:16", "--write"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists("trader-in/orb/dashboard.html"))
        with open("trader-in/orb/dashboard.html", encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("<svg", html)
        self.assertIn("NIFTY", html)

    def test_mode_switch_needs_a_confirm_to_go_live(self):
        code, out, err = run(["mode", "set", "live"])
        self.assertEqual(code, 1)
        self.assertIn("--confirm", err)
        code, out, err = run(["mode", "show"])
        self.assertEqual(json.loads(out)["mode"], "paper")
        code, out, err = run(["mode", "set", "live", "--confirm", "yes, go live"])
        self.assertEqual(code, 0)
        code, out, err = run(["mode", "show"])
        self.assertEqual(json.loads(out)["mode"], "live")
        code, out, err = run(["mode", "set", "paper"])   # never needs a confirm
        self.assertEqual(code, 0)
        code, out, err = run(["mode", "show"])
        self.assertEqual(json.loads(out)["mode"], "paper")

    def test_live_order_then_fill_records_the_real_price(self):
        run(["mode", "set", "live", "--confirm", "test"])
        code, out, err = run(["check", "--broker-bars", TIME_EXIT, "--broker-chain", CHAIN,
                              "--now", "2026-10-19 09:50", "--no-fetch", "--write"])
        self.assertEqual(code, 0)
        self.assertIn("LIVE ORDER READY", out)
        self.assertIn('"transactionType": "BUY"', out)
        with open("trader-in/orb/day-2026-10-19.json") as fh:
            self.assertNotIn("entry", json.load(fh)["fills"])
        code, out, err = run(["fill", "--leg", "entry", "--price", "142.35", "--order-id", "DH1",
                              "--now", "2026-10-19 09:50"])
        self.assertEqual(code, 0)
        with open("trader-in/orb/day-2026-10-19.json") as fh:
            entry = json.load(fh)["fills"]["entry"]
        self.assertEqual(entry["price"], 142.35)
        self.assertEqual(entry["side"], "bullish")
        self.assertEqual(entry["index_price"], 24050.0)

    def test_fill_refuses_a_leg_with_nothing_pending(self):
        code, out, err = run(["fill", "--leg", "entry", "--price", "1.0", "--now", "2026-10-19 09:50"])
        self.assertEqual(code, 1)
        self.assertIn("run `check` first", err)

    def test_config_set_rejects_a_bad_combination(self):
        code, out, err = run(["config", "set", "--exit-time", "14:00", "--no-new-trade-after", "15:00"])
        self.assertEqual(code, 1)
        self.assertIn("no_new_trade_after", err)
        # nothing was saved
        code, out, err = run(["config", "show"])
        self.assertEqual(json.loads(out)["exit_time"], "15:15")

    def test_no_breakout_day_has_no_trades(self):
        run(["check", "--broker-bars", NO_BREAKOUT, "--now", "2026-10-19 15:05", "--no-fetch", "--write"])
        code, out, err = run(["trades", "--now", "2026-10-19 15:05"])
        self.assertIn("no trades", out)

    def test_symbol_flag_keeps_its_own_state_alongside_nifty(self):
        code, out, err = run(["check", "--symbol", "FIVESTAR", "--broker-bars", TIME_EXIT,
                              "--now", "2026-10-19 09:50", "--no-fetch", "--write", "--premium", "142.35"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists("trader-in/orb/day-FIVESTAR-2026-10-19.json"))
        # NIFTY's own (unsuffixed) day file is untouched by a FIVESTAR run
        self.assertFalse(os.path.exists("trader-in/orb/day-2026-10-19.json"))
        run(["check", "--broker-bars", TIME_EXIT, "--now", "2026-10-19 09:50", "--no-fetch", "--write",
             "--premium", "142.35"])
        self.assertTrue(os.path.exists("trader-in/orb/day-2026-10-19.json"))
        code, out, err = run(["check", "--symbol", "FIVESTAR", "--broker-bars", TIME_EXIT,
                              "--now", "2026-10-19 15:16", "--no-fetch", "--write", "--premium", "210.80"])
        self.assertIn("EXITED", out)
        code, out, err = run(["trades", "--all", "--symbol", "FIVESTAR"])
        self.assertIn("FIVESTAR", out)
        self.assertNotIn("no trades", out)
        code, out, err = run(["trades", "--all", "--symbol", "NIFTY"])
        self.assertIn("no trades", out)  # NIFTY's own leg was never filled in this test

    def test_config_set_underlying_and_strike_step(self):
        code, out, err = run(["config", "set", "--underlying", "fivestar", "--strike-step", "10"])
        self.assertEqual(code, 0)
        cfg_now = json.loads(out)
        self.assertEqual(cfg_now["underlying"], "FIVESTAR")
        self.assertEqual(cfg_now["strike_step"], 10)


class SkillDoc(unittest.TestCase):
    def test_skill_md_mentions_the_safety_rules(self):
        with open(os.path.join(ROOT, "india-orb", "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Needs approval", text)
        self.assertIn("paper", text.lower())
        self.assertIn("Dhan", text)
        self.assertIn("confirm", text.lower())


if __name__ == "__main__":
    unittest.main()
