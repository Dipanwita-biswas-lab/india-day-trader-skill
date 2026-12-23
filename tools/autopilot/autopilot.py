#!/usr/bin/env python3
"""Autopilot: run the whole entry -> stop/target -> probability -> size -> risk-check
chain for you, and explain the choice in plain English (tools/autopilot).

A 1-hour-a-day trader running this pack by hand types five commands per candidate
(india-entry, india-exit, india-timemachine, india-budget, india-risk) and picks the
stop/target by feel. This tool does the typing and the picking: for each candidate
stop/target combo it asks india-timemachine "if I actually took this trade, what
would 10,000 replays of today say", keeps only combos that clear your config's
min_reward_risk, and keeps the one with the highest net-of-charges expected R
(avg_R_net) - the same number a disciplined trader would optimize for by hand, just
done at computer speed over more combos than anyone checks manually.

It never places an order and never decides FOR you. It stops at a sized, risk-checked
ticket and tells you to review it with india-broker/ticket.py show, then approve it
yourself with an explicit yes - the same gate every order in this pack already goes
through.

Not one of the pack's 11 official skills: added 2026-12-18, lives in tracked code
(this folder), like tools/perflog, tools/regime, tools/sector and tools/dailyreview.
No SKILL.md, not in the plugin manifest, out of tests/test_repo.py's identity checks.

    autopilot.py run RELIANCE --config trader-in/config.json --write
    autopilot.py scan --config trader-in/config.json --top 5

Each stage is the real skill's own script, run as a subprocess exactly as you would
run it yourself - this tool adds no new trading logic of its own, only the loop that
tries several stop/target combos and the arithmetic that ranks them. If any stage
errors (bad config, network down, a refusal), that symbol is skipped and the reason
is shown; nothing else is affected.

Education and tooling, not financial advice.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENTRY_PY = os.path.join(ROOT, "india-entry", "entry.py")
EXIT_PY = os.path.join(ROOT, "india-exit", "exit.py")
TIMEMACHINE_PY = os.path.join(ROOT, "india-timemachine", "timemachine.py")
SIZE_PY = os.path.join(ROOT, "india-budget", "size.py")
CHECK_PY = os.path.join(ROOT, "india-risk", "check.py")
SCAN_PY = os.path.join(ROOT, "india-scanner", "scan.py")

DEFAULT_STOPS = ["or-low", "or-mid", "atr:1.5", "atr:2.0"]
DEFAULT_TARGETS = ["1.5R", "2R", "3R"]
SCRATCH = os.path.join("trader-in", "_autopilot")


class AutopilotError(Exception):
    pass


def _sh(argv):
    """Run a stage's CLI, tolerate its own soft non-zero exits (e.g. "not triggered",
    "refused", "blocked"), and hand back whatever it printed as JSON. Only raise when
    it printed nothing JSON could parse - a real error, not a business-rule answer."""
    r = subprocess.run([sys.executable] + argv, cwd=ROOT, capture_output=True, text=True)
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        raise AutopilotError((r.stderr or r.stdout or "no output").strip().splitlines()[-1]
                              if (r.stderr or r.stdout) else "%s gave no output" % argv[0])
    return r.returncode, doc


def _common(extra, now=None, offline=None, config=None):
    argv = list(extra)
    if now:
        argv += ["--now", now]
    if offline:
        argv += ["--offline", offline]
    if config:
        argv += ["--config", config]
    return argv


def entry_check(symbol, setup, buffer_pct, or_minutes, interval, write_path, now, offline, config):
    argv = _common([ENTRY_PY, "check", symbol, "--setup", setup, "--json", "--write", write_path],
                   now, offline, config)
    if buffer_pct:
        argv += ["--buffer-pct", str(buffer_pct)]
    if or_minutes:
        argv += ["--or-minutes", str(or_minutes)]
    if interval:
        argv += ["--interval", interval]
    _, doc = _sh(argv)
    return doc


def exit_plan(entry_path, stop, target, write_path, now, offline):
    argv = _common([EXIT_PY, "plan", "--from", entry_path, "--stop", stop, "--target", target,
                     "--json", "--write", write_path], now, offline)
    code, doc = _sh(argv)
    if code != 0:
        raise AutopilotError(doc.get("error") or "exit.py could not plan %s/%s" % (stop, target))
    return doc


def tm_run(plan_path, now, offline):
    _, doc = _sh(_common([TIMEMACHINE_PY, "run", "--plan", plan_path, "--json"], now, offline))
    return doc


def size_order(plan_path, write_path, now, config):
    _, doc = _sh(_common([SIZE_PY, "--plan", plan_path, "--json", "--write", write_path], now, None, config))
    return doc


def risk_check(orders_path, now, config):
    argv = _common([CHECK_PY, "--orders", orders_path, "--json"], now, None, config)
    sector_map = os.path.join("trader-in", "sector_map.json")
    perf_log = os.path.join("trader-in", "performance.json")
    if os.path.exists(os.path.join(ROOT, sector_map)):
        argv += ["--sector-map", sector_map]
    if os.path.exists(os.path.join(ROOT, perf_log)):
        argv += ["--performance-log", perf_log]
    _, doc = _sh(argv)
    return doc


def best_combo(symbol, entry_path, stops, targets, min_reward_risk, min_win_prob, min_ev, now, offline):
    """Plan + replay every stop/target combo, keep the ones that clear min_reward_risk,
    min_win_prob and min_ev, and return the one with the highest net-of-charges expected
    R (avg_R_net) - the same figure india-timemachine already prints per plan, just
    compared across more plans than a person checks by hand. Returns (winner, rows,
    note, cleared) where note explains why the winner won, or why nothing cleared the
    floor, and cleared says whether the winner actually cleared it (a real edge) or is
    just the least-bad of a bad bunch (every box ticked, but not worth taking)."""
    rows = []
    for stop in stops:
        for target in targets:
            cand_path = os.path.join(SCRATCH, "plan-%s-%s-%s.json" %
                                     (symbol, stop.replace(":", "_").replace(".", "_"), target.replace(".", "_")))
            try:
                plan = exit_plan(entry_path, stop, target, cand_path, now, offline)
            except AutopilotError:
                continue
            tm = tm_run(cand_path, now, offline)
            mc = tm.get("mc") or {}
            rows.append({
                "stop": stop, "target": target, "reward_risk": plan.get("reward_risk"),
                "stop_price": plan.get("stop"), "target_price": plan.get("target"),
                "avg_R_net": mc.get("avg_R_net"), "avg_R": mc.get("avg_R"),
                "p_green": mc.get("p_green"), "p_target": mc.get("p_target"), "p_stop": mc.get("p_stop"),
            })
    winner, note, cleared = pick_winner(rows, min_reward_risk, min_win_prob, min_ev)
    return winner, rows, note, cleared


def pick_winner(rows, min_reward_risk, min_win_prob, min_ev):
    """Pure selection logic over already-simulated candidate rows (see best_combo):
    the eligible ones are those clearing all three floors; the winner is whichever of
    those has the highest net-of-charges expected R, or, if none clear the floor, the
    least-bad of the whole set (cleared=False warns the caller not to call that a trade).
    Split out from best_combo so the ranking rule itself can be tested without running
    any subprocess."""
    if not rows:
        return None, "No stop/target combo could even be planned.", False
    eligible = [r for r in rows if (r["reward_risk"] or 0) >= min_reward_risk and (r["p_green"] or 0) >= min_win_prob
                and (r["avg_R_net"] if r["avg_R_net"] is not None else -999) >= min_ev]
    pool, note, cleared = eligible, None, bool(eligible)
    if not eligible:
        pool = rows
        note = ("None of the %d combos tried cleared your %.1f reward:risk / %.0f%% win-probability / %.2fR "
                "expectancy floor - showing the least-bad one. This is not a trade to take, just the option that "
                "loses you the least if you insist." % (len(rows), min_reward_risk, min_win_prob * 100, min_ev))
    winner = max(pool, key=lambda r: (r["avg_R_net"] if r["avg_R_net"] is not None else -999))
    if note is None:
        note = ("%s stop / %s target: highest net-of-charges expected R (%.2fR) among the %d combos that cleared "
                "your %.1f reward:risk floor%s%s." %
                (winner["stop"], winner["target"], winner["avg_R_net"], len(eligible), min_reward_risk,
                 (" and %.0f%% win-probability floor" % (min_win_prob * 100)) if min_win_prob else "",
                 (" and %.2fR expectancy floor" % min_ev) if min_ev else ""))
    return winner, note, cleared


def run_pipeline(symbol, a):
    """The full chain for one symbol. Returns a result dict; never raises for a
    business-rule "no trade here" outcome (status explains why), only for a real
    tool failure that stops the chain early."""
    os.makedirs(os.path.join(ROOT, SCRATCH), exist_ok=True)
    entry_path = os.path.join(SCRATCH, "entry-%s.json" % symbol)
    res = entry_check(symbol, a.setup, a.buffer_pct, a.or_minutes, a.interval, entry_path, a.now, a.offline, a.config)
    if res.get("status") != "triggered":
        return {"symbol": symbol, "status": res.get("status"), "reason": res.get("reason")}
    cfg_path = os.path.join(ROOT, a.config) if not os.path.isabs(a.config) else a.config
    min_rr = 1.0
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, encoding="utf-8") as fh:
                min_rr = json.load(fh).get("min_reward_risk", 1.0) or 1.0
        except (OSError, ValueError):
            pass
    winner, rows, note, cleared = best_combo(symbol, entry_path, a.stops, a.targets, min_rr, a.min_win_prob,
                                             a.min_ev, a.now, a.offline)
    if winner is None:
        return {"symbol": symbol, "status": "no_plan", "reason": note}
    final_plan = exit_plan(entry_path, winner["stop"], winner["target"], os.path.join("trader-in", "plan.json"),
                            a.now, a.offline)
    orders_path = os.path.join("trader-in", "orders.json")
    sizing = size_order(os.path.join("trader-in", "plan-%s.json" % symbol), orders_path, a.now, a.config)
    order = (sizing.get("orders") or [None])[0]
    if not order:
        return {"symbol": symbol, "status": "refused", "reason": (sizing.get("sizing") or {}).get("refusal"),
                "candidates": rows, "why": note}
    risk = risk_check(os.path.join("trader-in", "orders-%s.json" % symbol), a.now, a.config)
    if risk.get("block"):
        status = "blocked"
    elif not cleared:
        status = "marginal"
    else:
        status = "ready"
    return {
        "symbol": symbol, "status": status,
        "entry": res, "plan": final_plan, "sizing": sizing.get("sizing"), "order": order,
        "risk": risk, "candidates": rows, "why": note,
    }


def describe(result):
    sym = result["symbol"]
    status = result["status"]
    if status in ("waiting", "expired", "no_plan"):
        return ["%s: %s (%s)" % (sym, status, result.get("reason") or "")]
    if status == "refused":
        return ["%s: india-budget refused this order (%s)" % (sym, result.get("reason") or "unknown reason"),
                result.get("why") or ""]
    headline = {"ready": "READY - sized and risk-checked, not placed",
               "marginal": "MARGINAL - passed risk/budget, but not your own expectancy/probability floor",
               "blocked": "BLOCKED by india-risk"}[status]
    lines = ["%s: %s" % (sym, headline)]
    lines.append("  " + result["why"])
    p = result["plan"]
    s = result["sizing"] or {}
    lines.append("  entry %s  stop %s  target %s  qty %s  max loss ~Rs %s  reward:risk %s"
                 % (p.get("entry"), p.get("stop"), p.get("target"), s.get("qty"), s.get("max_loss"),
                    p.get("reward_risk")))
    winner_row = next((c for c in result["candidates"]
                       if c["stop_price"] == p.get("stop") and c["target_price"] == p.get("target")), None)
    if winner_row:
        lines.append("  probability: %.0f%% reach target, %.0f%% hit stop, %.0f%% finish green; "
                     "expected %.2fR gross / %.2fR net of charges, over %d replays"
                     % ((winner_row["p_target"] or 0) * 100, (winner_row["p_stop"] or 0) * 100,
                        (winner_row["p_green"] or 0) * 100, winner_row["avg_R"] or 0, winner_row["avg_R_net"] or 0,
                        10000))
    if status == "blocked":
        for row in result["risk"].get("results") or []:
            if row.get("verdict") == "BLOCK":
                for reason in row.get("reasons") or []:
                    lines.append("  BLOCK: " + reason)
    elif status == "marginal":
        lines.append("  Not recommended. Nothing has been placed; this is shown so you can see why it was passed over.")
    else:
        lines.append("  Next: india-broker/ticket.py show, then approve with your own explicit yes. "
                     "Nothing has been placed.")
    return lines


def cmd_run(a):
    try:
        result = run_pipeline(a.symbol, a)
    except AutopilotError as e:
        print("autopilot.py: %s" % e, file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(os.path.join(ROOT, SCRATCH), ignore_errors=True)
    if a.write:
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    if a.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("\n".join(describe(result)))
        if a.write:
            print("Wrote %s." % a.write)
    return 0 if result["status"] in ("ready", "marginal", "waiting") else 1


def cmd_scan(a):
    argv = [SCAN_PY, "orb", "--json"]
    if a.now:
        argv += ["--now", a.now]
    if a.offline:
        argv += ["--offline", a.offline]
    code, doc = _sh(argv)
    if code != 0 and not doc.get("hits"):
        print("autopilot.py: scan found nothing (%s)" % (doc.get("note") or "see india-scanner directly"),
              file=sys.stderr)
        return 1
    results = []
    for hit in doc.get("hits", []):
        sym = hit["symbol"]
        sub = argparse.Namespace(symbol=sym, setup=a.setup, buffer_pct=a.buffer_pct, or_minutes=a.or_minutes,
                                 interval=a.interval, stops=a.stops, targets=a.targets, min_win_prob=a.min_win_prob,
                                 min_ev=a.min_ev, now=a.now, offline=a.offline, config=a.config, write=None,
                                 json=False)
        try:
            results.append(run_pipeline(sym, sub))
        except AutopilotError as e:
            results.append({"symbol": sym, "status": "error", "reason": str(e)})
    shutil.rmtree(os.path.join(ROOT, SCRATCH), ignore_errors=True)

    def expected_r(r):
        return next((c["avg_R_net"] for c in r["candidates"]
                    if c["stop_price"] == r["plan"].get("stop") and c["target_price"] == r["plan"].get("target")),
                   0) or 0

    ready = sorted((r for r in results if r["status"] == "ready"), key=expected_r, reverse=True)
    marginal = sorted((r for r in results if r["status"] == "marginal"), key=expected_r, reverse=True)
    if a.top:
        ready = ready[:a.top]
    if a.json:
        print(json.dumps({"scanned": len(results), "ready": ready, "marginal": marginal}, indent=2,
                         ensure_ascii=False))
    else:
        print("%d of %d scan hits ready (sized, risk-checked, cleared your probability/expectancy floor), "
             "best expected R first:" % (len(ready), len(results)))
        for r in ready:
            print("\n".join(describe(r)))
        if marginal:
            print("\n%d more triggered and passed risk/budget, but not your expectancy/probability floor "
                 "(shown, not recommended):" % len(marginal))
            for r in marginal:
                print("\n".join(describe(r)))
    return 0 if (ready or marginal) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Autopilot: entry through risk-check, automatically, stopping short of the order (tools/autopilot).")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--config", default=os.path.join("trader-in", "config.json"))
        p.add_argument("--setup", default="orb", choices=["orb"])
        p.add_argument("--buffer-pct", type=float, default=0.0)
        p.add_argument("--or-minutes", type=int, default=0)
        p.add_argument("--interval", choices=["5m", "1m"])
        p.add_argument("--stops", default=",".join(DEFAULT_STOPS),
                       help="comma list of india-exit --stop values to try, e.g. or-low,or-mid,atr:1.5,atr:2.0")
        p.add_argument("--targets", default=",".join(DEFAULT_TARGETS),
                       help="comma list of india-exit --target values to try, e.g. 1.5R,2R,3R")
        p.add_argument("--min-win-prob", type=float, default=0.0,
                       help="skip combos india-timemachine gives less than this probability of finishing green "
                            "(0-1); the config's min_reward_risk is always applied too")
        p.add_argument("--min-ev", type=float, default=0.0,
                       help="only call a combo READY if its simulated net-of-charges expected R (avg_R_net) is at "
                            "least this; a combo that clears risk/budget but not this is marked MARGINAL instead "
                            "(default 0: refuse to call a negative-expectancy setup ready)")
        p.add_argument("--now", help='pretend it is this India time, e.g. "2026-10-19 09:50"')
        p.add_argument("--offline", metavar="FILE", help="saved Yahoo chart JSON, no network")

    p = sub.add_parser("run", help="the full chain for one symbol")
    p.add_argument("symbol")
    common(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", nargs="?", const=os.path.join("trader-in", "autopilot.json"), metavar="PATH")

    p = sub.add_parser("scan", help="india-scanner's hits, each run through the full chain")
    common(p)
    p.add_argument("--top", type=int, help="keep only the N best by expected net R")
    p.add_argument("--json", action="store_true")

    a = ap.parse_args(argv)
    if a.cmd == "run":
        a.stops = [s.strip() for s in a.stops.split(",") if s.strip()]
        a.targets = [t.strip() for t in a.targets.split(",") if t.strip()]
        return cmd_run(a)
    if a.cmd == "scan":
        a.stops = [s.strip() for s in a.stops.split(",") if s.strip()]
        a.targets = [t.strip() for t in a.targets.split(",") if t.strip()]
        return cmd_scan(a)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
