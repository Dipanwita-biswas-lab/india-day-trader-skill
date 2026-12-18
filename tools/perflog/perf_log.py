#!/usr/bin/env python3
"""Running performance log for the india-day-trader paper pipeline (india-perflog).

Appends one row per closed trade to trader-in/performance.json (a plain
list, newest last) and prints cumulative stats: win rate, average P&L,
average R multiple, and a day-by-day running total.

Not one of the original 11 skills: added 2026-12-18 so day-by-day paper
results can be reviewed as a track record instead of one day at a time.
Lives in tracked code (this folder), not trader-in/ (gitignored, and meant
for runtime trading data, not logic) - a container reset or a cleared
trader-in/ loses the data, never the tool.

    perf_log.py record --symbol SYM --qty N --entry E --exit X --reason {stop,target,flat-by} --date YYYY-MM-DD
    perf_log.py summary [--json]

`record` is best-effort about charges: it looks for the round-trip charges
india-budget estimated for that symbol in trader-in/orders[-1L]-<SYM>.json
(the figure it printed as "max loss ... incl. ₹X charges"). That estimate
assumes an exit at the planned stop, so it is approximate for a trade that
actually exited at its target or at flat-by - real STT/brokerage scale
with the exit price too. When no such file is found, the row is logged
gross-only and both the row and the summary say so plainly, rather than
silently treating gross as net.
"""
import argparse
import glob
import json
import os

# Plain trader-in/... paths, relative to the working directory - like every
# other script in this pack (india-budget's size.py, india-alerts' alerts.py,
# ...). This script is installed under ~/.claude/skills/india-perflog/, so a
# path relative to *this file* would not find trader-in/ at all; it is
# trader-in/ next to wherever the pack is actually run from that matters.


def load(log_path):
    if os.path.exists(log_path):
        with open(log_path) as fh:
            return json.load(fh)
    return []


def save(log_path, rows):
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    with open(log_path, "w") as fh:
        json.dump(rows, fh, indent=2)


def plan_risk_per_share(plan_dir, symbol):
    path = os.path.join(plan_dir, f"plan-{symbol}.json")
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh).get("risk_per_share")
    return None


def estimated_charges(orders_dir, symbol):
    """Best-effort: the round-trip charges india-budget last estimated for
    this symbol (assumes an exit at the plan's stop - approximate for any
    other exit). Prefers the newest order file for the symbol."""
    candidates = sorted(
        glob.glob(os.path.join(orders_dir, f"orders-1L-{symbol}.json"))
        + glob.glob(os.path.join(orders_dir, f"orders-{symbol}.json")),
        key=os.path.getmtime, reverse=True,
    )
    for path in candidates:
        try:
            with open(path) as fh:
                d = json.load(fh)
            orders = d.get("orders") or []
            if orders and orders[0].get("tradingsymbol") == symbol:
                charges = orders[0].get("plan", {}).get("charges")
                if charges is not None:
                    return charges
        except (json.JSONDecodeError, OSError):
            continue
    return None


def cmd_record(args):
    if args.qty <= 0:
        raise SystemExit(f"--qty must be positive, got {args.qty}")
    if args.entry <= 0 or args.exit <= 0:
        raise SystemExit(f"--entry and --exit must be positive prices, got {args.entry}, {args.exit}")

    rows = load(args.log)
    for r in rows:
        if (r["date"], r["symbol"], r["qty"], r["exit"], r["reason"]) == (
            args.date, args.symbol, args.qty, args.exit, args.reason
        ):
            print(f"Already logged: {args.symbol} {args.date} qty {args.qty} exit {args.exit} ({args.reason}) - skipped")
            return

    pnl_gross = round(args.qty * (args.exit - args.entry), 2)
    pct_gross = round(pnl_gross / (args.qty * args.entry) * 100, 3)

    charges = args.charges if args.charges is not None else estimated_charges(args.orders_dir, args.symbol)
    pnl_net = round(pnl_gross - charges, 2) if charges is not None else None
    pct_net = round(pnl_net / (args.qty * args.entry) * 100, 3) if pnl_net is not None else None

    risk_per_share = plan_risk_per_share(args.plan_dir, args.symbol)
    r_multiple = round((args.exit - args.entry) / risk_per_share, 2) if risk_per_share else None

    row = {
        "date": args.date,
        "symbol": args.symbol,
        "side": "buy",
        "qty": args.qty,
        "entry": args.entry,
        "exit": args.exit,
        "reason": args.reason,  # stop | target | flat-by
        "pnl_gross_inr": pnl_gross,
        "pct_return_gross": pct_gross,
        "charges_inr": charges,
        "charges_estimated": args.charges is None and charges is not None,
        "pnl_net_inr": pnl_net,
        "pct_return_net": pct_net,
        "r_multiple": r_multiple,
    }
    rows.append(row)
    save(args.log, rows)

    pnl_for_print = pnl_net if pnl_net is not None else pnl_gross
    basis = "net" if pnl_net is not None else "gross (charges unknown)"
    print(f"Logged: {args.symbol} {args.date} qty {args.qty} {args.entry}->{args.exit} "
          f"({args.reason}) P&L {'+' if pnl_for_print >= 0 else ''}{pnl_for_print} {basis}"
          + (f", {r_multiple}R" if r_multiple is not None else ""))


def cmd_summary(args):
    rows = load(args.log)
    if not rows:
        print("No trades logged yet.")
        return
    dates = sorted(set(r["date"] for r in rows))
    n = len(rows)

    def pnl_of(r):
        return r["pnl_net_inr"] if r.get("pnl_net_inr") is not None else r["pnl_gross_inr"]

    missing_charges = sum(1 for r in rows if r.get("pnl_net_inr") is None)
    total = sum(pnl_of(r) for r in rows)
    wins = [r for r in rows if pnl_of(r) > 0]
    losses = [r for r in rows if pnl_of(r) < 0]
    flat = [r for r in rows if pnl_of(r) == 0]
    win_rate = round(len(wins) / n * 100, 1)
    avg_pnl = round(total / n, 2)
    r_vals = [r["r_multiple"] for r in rows if r.get("r_multiple") is not None]
    avg_r = round(sum(r_vals) / len(r_vals), 2) if r_vals else None

    basis_note = " (net of estimated charges)" if missing_charges < n else ""
    print(f"Performance log: {n} closed trade(s) across {len(dates)} day(s), {dates[0]} to {dates[-1]}")
    print(f"Total realized P&L{basis_note}: {'+' if total >= 0 else ''}{round(total, 2)}")
    if missing_charges:
        print(f"  ({missing_charges} of {n} trade(s) had no charges estimate on file - counted gross for those)")
    print(f"Win rate: {len(wins)}W / {len(losses)}L / {len(flat)} flat = {win_rate}%")
    print(f"Average P&L per trade: {'+' if avg_pnl >= 0 else ''}{avg_pnl}")
    if avg_r is not None:
        print(f"Average R multiple: {avg_r}R")

    print("\nBy day:")
    running = 0.0
    for d in dates:
        day_rows = [r for r in rows if r["date"] == d]
        day_pnl = sum(pnl_of(r) for r in day_rows)
        running += day_pnl
        print(f"  {d}: {len(day_rows)} trade(s), {'+' if day_pnl >= 0 else ''}{round(day_pnl, 2)} "
              f"-> running total {'+' if running >= 0 else ''}{round(running, 2)}")

    if args.json:
        print(json.dumps({
            "trades": n, "days": len(dates), "total_pnl": round(total, 2),
            "win_rate_pct": win_rate, "avg_pnl": avg_pnl, "avg_r": avg_r,
            "trades_missing_charges": missing_charges,
        }))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Running P&L / performance log (india-perflog)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    rec = sub.add_parser("record", help="log one closed trade")
    rec.add_argument("--symbol", required=True)
    rec.add_argument("--qty", type=int, required=True)
    rec.add_argument("--entry", type=float, required=True)
    rec.add_argument("--exit", type=float, required=True)
    rec.add_argument("--reason", required=True, choices=["stop", "target", "flat-by"])
    rec.add_argument("--date", required=True, help="YYYY-MM-DD")
    rec.add_argument("--charges", type=float, default=None,
                      help="round-trip charges in rupees, if already known; "
                           "otherwise looked up from the symbol's order file")
    rec.add_argument("--log", default="trader-in/performance.json")
    rec.add_argument("--plan-dir", default="trader-in", help="where plan-<SYMBOL>.json files live")
    rec.add_argument("--orders-dir", default="trader-in", help="where orders[-1L]-<SYMBOL>.json files live")
    rec.set_defaults(func=cmd_record)

    summ = sub.add_parser("summary", help="print cumulative stats")
    summ.add_argument("--json", action="store_true")
    summ.add_argument("--log", default="trader-in/performance.json")
    summ.set_defaults(func=cmd_summary)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
