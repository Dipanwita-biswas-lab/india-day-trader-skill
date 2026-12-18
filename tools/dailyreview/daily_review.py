#!/usr/bin/env python3
"""Daily review: today's trades, the market regime, orders placed, and the last risk
check, pulled into one summary (india-dailyreview).

tools/perflog tracks every closed trade, tools/regime reads the market once a day,
tools/sector and india-risk both decide one order at a time - nothing puts today's
own slice of all four side by side, so a 1-hour-a-day trader has to run four
separate commands to answer "how did today actually go". This tool reads what
those already wrote (no network, no new state of its own) and says it in one place.

Not one of the pack's 11 official skills: added 2026-12-19, lives in tracked code
(this folder), like tools/perflog, tools/regime and tools/sector. No SKILL.md, not
in the plugin manifest, out of tests/test_repo.py's identity checks.

    daily_review.py run [--date YYYY-MM-DD] [--write] [--json]

Reads, each independently optional (a missing or stale file is noted, never an
error):

  trader-in/performance.json   tools/perflog/perf_log.py record - today's closed
                                trades: win/loss/flat, net P&L, average R, and the
                                current consecutive-loss streak (the same count
                                india-risk's circuit breaker uses)
  trader-in/regime.json        tools/regime/regime.py check --write - today's
                                market regime, if it was run today (a regime.json
                                from an earlier day is marked stale, not shown as
                                current)
  trader-in/state/broker.json  india-broker/ticket.py - orders actually placed
                                today (entries vs exits, which symbols)
  trader-in/state/risk.json    india-risk/check.py - the most recent check's
                                pass/block counts and any BLOCK reasons, if that
                                check was run today

Education and tooling, not financial advice.
"""
import argparse
import datetime
import json
import os

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def today_ist(now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    return now.astimezone(IST).date().isoformat()


def load_list(path):
    """A JSON file holding a list (trader-in/performance.json), or [] if missing,
    unreadable, or not actually a list."""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def load_dict(path):
    """A JSON file holding an object (regime.json, broker.json, risk.json), or None
    if missing, unreadable, or not actually an object."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def pnl_of(row):
    v = row.get("pnl_net_inr")
    return v if v is not None else row.get("pnl_gross_inr")


def r_of(row):
    v = row.get("r_multiple_net")
    return v if v is not None else row.get("r_multiple")


def today_trades(rows, date):
    return [r for r in rows if r.get("date") == date]


def consecutive_losses(rows):
    """rows: already date-filtered, oldest first (as perf_log.py appends them). How
    many of the most recent trades in a row were losses - the same rule india-risk's
    circuit breaker (check.consecutive_losses_today) counts, read back here from the
    same file rather than recomputed against the whole log."""
    streak = 0
    for r in reversed(rows):
        p = pnl_of(r)
        if p is None or p >= 0:
            break
        streak += 1
    return streak


def trade_summary(rows):
    """rows: today's perf_log.py rows. Pure function."""
    if not rows:
        return {"trades": 0, "wins": 0, "losses": 0, "flat": 0, "total_pnl": 0.0,
                "avg_r": None, "gross_only": 0, "consecutive_losses": 0, "symbols": []}
    pnls = [pnl_of(r) for r in rows]
    known = [p for p in pnls if p is not None]
    wins = sum(1 for p in known if p > 0)
    losses = sum(1 for p in known if p < 0)
    flat = sum(1 for p in known if p == 0)
    r_vals = [r_of(r) for r in rows if r_of(r) is not None]
    return {
        "trades": len(rows), "wins": wins, "losses": losses, "flat": flat,
        "total_pnl": round(sum(known), 2),
        "avg_r": round(sum(r_vals) / len(r_vals), 2) if r_vals else None,
        "gross_only": sum(1 for r in rows if r.get("pnl_net_inr") is None),
        "consecutive_losses": consecutive_losses(rows),
        "symbols": sorted({r.get("symbol") for r in rows if r.get("symbol")}),
    }


def regime_snapshot(doc, date):
    if not doc:
        return {"available": False}
    return {"available": True, "stale": doc.get("as_of") != date, "as_of": doc.get("as_of"),
            "regime": doc.get("regime"), "note": doc.get("note")}


def orders_today(state_doc, date):
    orders = (state_doc or {}).get("orders") or []
    placed = [o for o in orders if o.get("status") == "placed" and o.get("date") == date]
    entries = sum(1 for o in placed if str(o.get("side", "")).lower() == "buy")
    exits = sum(1 for o in placed if str(o.get("side", "")).lower() == "sell")
    return {"placed": len(placed), "entries": entries, "exits": exits,
            "symbols": sorted({o.get("symbol") for o in placed if o.get("symbol")})}


def risk_snapshot(doc, date):
    if not doc or doc.get("date") != date:
        return {"available": False}
    results = doc.get("results") or []
    blocked = [{"symbol": r.get("symbol"), "reasons": r.get("reasons") or []}
               for r in results if r.get("verdict") == "BLOCK"]
    return {"available": True, "checked_at": doc.get("now_ist"), "pass": doc.get("pass"),
            "block": doc.get("block"), "blocked": blocked}


def build_report(date, perf_rows, regime_doc, broker_doc, risk_doc):
    rows = today_trades(perf_rows, date)
    return {
        "date": date,
        "trades": trade_summary(rows),
        "regime": regime_snapshot(regime_doc, date),
        "orders": orders_today(broker_doc, date),
        "risk": risk_snapshot(risk_doc, date),
    }


def _fmt(x):
    return "%s%s" % ("+" if x >= 0 else "", x)


def describe(report):
    t, r, o, k = report["trades"], report["regime"], report["orders"], report["risk"]
    lines = ["Daily review for %s (IST)" % report["date"], ""]

    if t["trades"]:
        lines.append("Trades closed today: %d (%dW/%dL/%d flat), net P&L %s%s"
                     % (t["trades"], t["wins"], t["losses"], t["flat"], _fmt(t["total_pnl"]),
                        " (%d of these had no charges estimate on file - counted gross)" % t["gross_only"]
                        if t["gross_only"] else ""))
        if t["avg_r"] is not None:
            lines.append("  Average R: %sR" % _fmt(t["avg_r"]))
        lines.append("  Consecutive losses right now: %d" % t["consecutive_losses"])
        lines.append("  Symbols: %s" % ", ".join(t["symbols"]))
    else:
        lines.append("No trades closed today yet (trader-in/performance.json has nothing for %s)."
                     % report["date"])
    lines.append("")

    if not r["available"]:
        lines.append("Market regime: not available (run tools/regime/regime.py check --write).")
    elif r["stale"]:
        lines.append("Market regime: stale - last written %s, not today. Run tools/regime/regime.py "
                     "check --write." % r["as_of"])
    else:
        lines.append("Market regime: %s" % r["regime"])
        lines.append("  %s" % r["note"])
    lines.append("")

    if o["placed"]:
        lines.append("Orders placed today (india-broker): %d (%d entries, %d exits)"
                     % (o["placed"], o["entries"], o["exits"]))
        lines.append("  Symbols: %s" % ", ".join(o["symbols"]))
    else:
        lines.append("No orders placed today yet (trader-in/state/broker.json has nothing for %s)."
                     % report["date"])
    lines.append("")

    if not k["available"]:
        lines.append("india-risk: no check recorded today (trader-in/state/risk.json is from another "
                     "day, or missing).")
    else:
        lines.append("Last risk check (%s IST): %d passed, %d blocked" % (k["checked_at"], k["pass"], k["block"]))
        for b in k["blocked"]:
            lines.append("  BLOCK %s: %s" % (b["symbol"], "; ".join(b["reasons"])))

    lines.append("")
    lines.append("A read-only summary of files the rest of the pack already wrote - it changes "
                 "nothing itself. Education and tooling, not financial advice.")
    return lines


def cmd_run(args):
    date = args.date or today_ist()
    perf_rows = load_list(args.performance_log)
    regime_doc = load_dict(args.regime_log)
    broker_doc = load_dict(args.broker_state)
    risk_doc = load_dict(args.risk_log)
    report = build_report(date, perf_rows, regime_doc, broker_doc, risk_doc)

    for line in describe(report):
        print(line)

    if args.write:
        d = os.path.dirname(args.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(args.write, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        print("\nWrote %s." % args.write)

    if args.json:
        print(json.dumps(report))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Today's trades, regime, orders and risk checks, in one "
                                              "place (india-dailyreview)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="print today's review")
    run.add_argument("--date", help="YYYY-MM-DD (default: today in IST)")
    run.add_argument("--performance-log", default="trader-in/performance.json")
    run.add_argument("--regime-log", default="trader-in/regime.json")
    run.add_argument("--broker-state", default="trader-in/state/broker.json")
    run.add_argument("--risk-log", default="trader-in/state/risk.json")
    run.add_argument("--write", nargs="?", const="trader-in/daily-review.json", metavar="PATH",
                     help="also save the report as JSON (default trader-in/daily-review.json)")
    run.add_argument("--json", action="store_true", help="also print the report as one JSON line")
    run.set_defaults(func=cmd_run)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
