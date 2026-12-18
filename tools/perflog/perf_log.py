#!/usr/bin/env python3
"""Running performance log for the india-day-trader paper pipeline (india-perflog).

Appends one row per closed trade to trader-in/performance.json (a plain
list, newest last) and prints cumulative stats: win rate, average P&L,
average R multiple (gross and net of charges), expectancy, a breakdown by
setup type, and a day-by-day running total. `chart` renders the equity
curve (cumulative P&L, trade by trade) as a standalone HTML file.

Not one of the original 11 skills: added 2026-12-18 so day-by-day paper
results can be reviewed as a track record instead of one day at a time.
Lives in tracked code (this folder), not trader-in/ (gitignored, and meant
for runtime trading data, not logic) - a container reset or a cleared
trader-in/ loses the data, never the tool.

    perf_log.py record --symbol SYM --qty N --entry E --exit X --reason {stop,target,flat-by} --date YYYY-MM-DD
    perf_log.py summary [--json]
    perf_log.py chart [--out FILE]

`record` is best-effort about charges: it looks for the round-trip charges
india-budget estimated for that symbol in trader-in/orders[-1L]-<SYM>.json
(the figure it printed as "max loss ... incl. ₹X charges"). That estimate
assumes an exit at the planned stop, so it is approximate for a trade that
actually exited at its target or at flat-by - real STT/brokerage scale
with the exit price too. When no such file is found, the row is logged
gross-only and both the row and the summary say so plainly, rather than
silently treating gross as net.

`record` also looks up the trade's setup (e.g. "orb", "level", or whatever
india-scanner tagged it) from trader-in/plan-<SYM>.json's own "setup"
field, unless `--setup` overrides it, so `summary` can break results down
by setup type. A trade with no setup on file (or an older log row from
before this field existed) is grouped under "unknown".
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


def plan_setup(plan_dir, symbol):
    path = os.path.join(plan_dir, f"plan-{symbol}.json")
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh).get("setup")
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
    # Every plan-<SYMBOL>.json / orders-<SYMBOL>.json india-exit and india-budget write is
    # named from their own already-uppercased symbol (NSE convention, used throughout this
    # pack); normalize here too so a lowercase --symbol still finds them instead of silently
    # falling back to gross-only.
    args.symbol = args.symbol.upper()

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
    risk_amount = risk_per_share * args.qty if risk_per_share else None
    # Gross R: the plain price move against the planned risk. Net R: the
    # same move after charges - the honest number, since two trades with
    # the same price move but different charges did not really earn the
    # same R.
    r_multiple = round(pnl_gross / risk_amount, 2) if risk_amount else None
    r_multiple_net = round(pnl_net / risk_amount, 2) if risk_amount and pnl_net is not None else None

    setup = args.setup if args.setup else plan_setup(args.plan_dir, args.symbol)

    row = {
        "date": args.date,
        "symbol": args.symbol,
        "side": "buy",
        "qty": args.qty,
        "entry": args.entry,
        "exit": args.exit,
        "reason": args.reason,  # stop | target | flat-by
        "setup": setup,
        "pnl_gross_inr": pnl_gross,
        "pct_return_gross": pct_gross,
        "charges_inr": charges,
        "charges_estimated": args.charges is None and charges is not None,
        "pnl_net_inr": pnl_net,
        "pct_return_net": pct_net,
        "r_multiple": r_multiple,
        "r_multiple_net": r_multiple_net,
    }
    rows.append(row)
    save(args.log, rows)

    pnl_for_print = pnl_net if pnl_net is not None else pnl_gross
    basis = "net" if pnl_net is not None else "gross (charges unknown)"
    r_bits = []
    if r_multiple is not None:
        r_bits.append(f"{r_multiple}R gross")
    if r_multiple_net is not None:
        r_bits.append(f"{r_multiple_net}R net")
    print(f"Logged: {args.symbol} {args.date} qty {args.qty} {args.entry}->{args.exit} "
          f"({args.reason}{', setup=' + setup if setup else ''}) P&L "
          f"{'+' if pnl_for_print >= 0 else ''}{pnl_for_print} {basis}"
          + (f", {' / '.join(r_bits)}" if r_bits else ""))


def pnl_of(r):
    return r["pnl_net_inr"] if r.get("pnl_net_inr") is not None else r["pnl_gross_inr"]


def r_of(r):
    """The best R multiple on file for a row: net of charges when known,
    else the plain gross-price R."""
    return r["r_multiple_net"] if r.get("r_multiple_net") is not None else r.get("r_multiple")


def _fmt(x, suffix=""):
    return f"{'+' if x >= 0 else ''}{x}{suffix}"


def expectancy(rows, value_of):
    """win% x avg win - loss% x avg loss, over whatever value_of(row) returns
    (rupees or R multiples) for the rows where it is not None. This is the
    same number as a plain average over those rows, but spelled out so the
    size of an average win and an average loss are visible on their own."""
    vals = [value_of(r) for r in rows if value_of(r) is not None]
    if not vals:
        return None, None, None, None
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v < 0]
    n = len(vals)
    win_rate = len(wins) / n
    loss_rate = len(losses) / n
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0  # negative
    exp = win_rate * avg_win + loss_rate * avg_loss
    return round(exp, 2), round(avg_win, 2), round(avg_loss, 2), round(win_rate * 100, 1)


def setup_breakdown(rows):
    groups = {}
    for r in rows:
        groups.setdefault(r.get("setup") or "unknown", []).append(r)
    out = {}
    for name, grp in sorted(groups.items()):
        n = len(grp)
        wins = [r for r in grp if pnl_of(r) > 0]
        losses = [r for r in grp if pnl_of(r) < 0]
        total = sum(pnl_of(r) for r in grp)
        r_vals = [r_of(r) for r in grp if r_of(r) is not None]
        avg_r = round(sum(r_vals) / len(r_vals), 2) if r_vals else None
        out[name] = {
            "trades": n,
            "win_rate_pct": round(len(wins) / n * 100, 1),
            "wins": len(wins), "losses": len(losses), "flat": n - len(wins) - len(losses),
            "total_pnl": round(total, 2),
            "avg_pnl": round(total / n, 2),
            "avg_r": avg_r,
        }
    return out


def cmd_summary(args):
    rows = load(args.log)
    if not rows:
        print("No trades logged yet.")
        return
    dates = sorted(set(r["date"] for r in rows))
    n = len(rows)

    missing_charges = sum(1 for r in rows if r.get("pnl_net_inr") is None)
    total = sum(pnl_of(r) for r in rows)
    wins = [r for r in rows if pnl_of(r) > 0]
    losses = [r for r in rows if pnl_of(r) < 0]
    flat = [r for r in rows if pnl_of(r) == 0]
    win_rate = round(len(wins) / n * 100, 1)
    avg_pnl = round(total / n, 2)
    r_vals = [r["r_multiple"] for r in rows if r.get("r_multiple") is not None]
    avg_r = round(sum(r_vals) / len(r_vals), 2) if r_vals else None
    r_net_vals = [r["r_multiple_net"] for r in rows if r.get("r_multiple_net") is not None]
    avg_r_net = round(sum(r_net_vals) / len(r_net_vals), 2) if r_net_vals else None

    exp_inr, avg_win_inr, avg_loss_inr, _ = expectancy(rows, pnl_of)
    exp_r, avg_win_r, avg_loss_r, _ = expectancy(rows, r_of)

    basis_note = " (net of estimated charges)" if missing_charges < n else ""
    print(f"Performance log: {n} closed trade(s) across {len(dates)} day(s), {dates[0]} to {dates[-1]}")
    print(f"Total realized P&L{basis_note}: {_fmt(round(total, 2))}")
    if missing_charges:
        print(f"  ({missing_charges} of {n} trade(s) had no charges estimate on file - counted gross for those)")
    print(f"Win rate: {len(wins)}W / {len(losses)}L / {len(flat)} flat = {win_rate}%")
    print(f"Average P&L per trade: {_fmt(avg_pnl)}")
    if avg_r is not None:
        r_bit = f"Average R multiple: {avg_r}R gross"
        if avg_r_net is not None:
            r_bit += f" / {avg_r_net}R net"
        print(r_bit)
    if avg_win_inr is not None:
        print(f"Avg win: {_fmt(avg_win_inr)} | Avg loss: {_fmt(avg_loss_inr)}")
        print(f"Expectancy: {_fmt(exp_inr)} per trade"
              + (f" ({_fmt(exp_r, 'R')} per trade)" if exp_r is not None else ""))

    breakdown = setup_breakdown(rows)
    if len(breakdown) > 1 or "unknown" not in breakdown:
        print("\nBy setup:")
        for name, s in breakdown.items():
            r_bit = f", avg {s['avg_r']}R" if s["avg_r"] is not None else ""
            print(f"  {name}: {s['trades']} trade(s), {s['wins']}W/{s['losses']}L/{s['flat']} flat "
                  f"({s['win_rate_pct']}%), total {_fmt(s['total_pnl'])}, avg {_fmt(s['avg_pnl'])}{r_bit}")

    print("\nBy day:")
    running = 0.0
    for d in dates:
        day_rows = [r for r in rows if r["date"] == d]
        day_pnl = sum(pnl_of(r) for r in day_rows)
        running += day_pnl
        print(f"  {d}: {len(day_rows)} trade(s), {_fmt(round(day_pnl, 2))} "
              f"-> running total {_fmt(round(running, 2))}")

    if args.json:
        print(json.dumps({
            "trades": n, "days": len(dates), "total_pnl": round(total, 2),
            "win_rate_pct": win_rate, "avg_pnl": avg_pnl, "avg_r": avg_r, "avg_r_net": avg_r_net,
            "expectancy_inr": exp_inr, "expectancy_r": exp_r,
            "trades_missing_charges": missing_charges,
            "by_setup": breakdown,
        }))


def cmd_chart(args):
    rows = load(args.log)
    if not rows:
        print("No trades logged yet.")
        return
    html = build_equity_curve_html(rows)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as fh:
        fh.write(html)
    total = sum(pnl_of(r) for r in rows)
    print(f"Wrote {args.out}: equity curve over {len(rows)} trade(s), total {_fmt(round(total, 2))}")


def build_equity_curve_html(rows):
    """A standalone HTML equity curve: cumulative P&L after each closed
    trade, in the order they were recorded. Inline SVG, no external
    libraries or network calls, light/dark via prefers-color-scheme."""
    running = 0.0
    points = []
    for r in rows:
        running += pnl_of(r)
        points.append({"label": f"{r['symbol']} {r['date']}", "value": round(running, 2)})

    width, height, pad_l, pad_r, pad_t, pad_b = 760, 320, 56, 24, 24, 40
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    values = [0.0] + [p["value"] for p in points]
    vmin, vmax = min(values), max(values)
    if vmin == vmax:
        vmin, vmax = vmin - 1, vmax + 1
    span = vmax - vmin

    def xy(i, v):
        x = pad_l + (i / max(len(points), 1)) * plot_w
        y = pad_t + (1 - (v - vmin) / span) * plot_h
        return x, y

    coords = [xy(0, 0.0)] + [xy(i + 1, p["value"]) for i, p in enumerate(points)]
    path_d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    zero_y = xy(0, 0.0)[1]
    final_value = points[-1]["value"]
    line_color = "var(--good)" if final_value >= 0 else "var(--critical)"
    # Skip the top/bottom axis labels when they would land on (or right next
    # to) the zero line's own "0" label and double up.
    show_vmax_label = abs(pad_t + 4 - zero_y) > 10
    show_vmin_label = abs((height - pad_b) - zero_y) > 10

    dots = "\n".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{"var(--good)" if p["value"] >= 0 else "var(--critical)"}">'
        f'<title>{p["label"]}: {"+" if p["value"] >= 0 else ""}{p["value"]}</title></circle>'
        for (x, y), p in zip(coords[1:], points)
    )

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>Equity curve</title>
<style>
  :root {{ --surface-1: #ffffff; --text-primary: #1a1a1a; --text-secondary: #5a5a5a;
           --grid: #e4e4e7; --good: #0aac23; --critical: #dc3c3d; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --surface-1: #15161a; --text-primary: #f2f2f2; --text-secondary: #a0a0a8; --grid: #2d2e33; }}
  }}
  body {{ background: var(--surface-1); color: var(--text-primary);
          font: 14px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 24px; }}
  h1 {{ font-size: 16px; margin: 0 0 4px; }}
  .sub {{ color: var(--text-secondary); margin: 0 0 16px; }}
  .total {{ font-weight: 600; }}
  text.axis {{ fill: var(--text-secondary); font-size: 11px; }}
</style></head>
<body>
  <h1>Equity curve (paper trading)</h1>
  <p class="sub">{len(points)} closed trade(s), {points[0]['label'].split()[-1]} to {points[-1]['label'].split()[-1]}
    &mdash; total P&amp;L: <span class="total" style="color:{line_color}">{'+' if final_value >= 0 else ''}{final_value}</span></p>
  <svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img"
       aria-label="Cumulative profit and loss over {len(points)} trades, ending at {final_value}">
    <line x1="{pad_l}" y1="{zero_y:.1f}" x2="{width - pad_r}" y2="{zero_y:.1f}" stroke="var(--grid)" stroke-dasharray="4 3"/>
    <text class="axis" x="{pad_l - 8}" y="{zero_y:.1f}" text-anchor="end" dominant-baseline="middle">0</text>
    {f'<text class="axis" x="{pad_l - 8}" y="{pad_t + 4}" text-anchor="end">{"+" if vmax >= 0 else ""}{round(vmax, 0):.0f}</text>' if show_vmax_label else ''}
    {f'<text class="axis" x="{pad_l - 8}" y="{height - pad_b}" text-anchor="end">{"+" if vmin >= 0 else ""}{round(vmin, 0):.0f}</text>' if show_vmin_label else ''}
    <path d="{path_d}" fill="none" stroke="{line_color}" stroke-width="2"/>
    {dots}
  </svg>
</body></html>
"""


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
    rec.add_argument("--setup", default=None,
                      help="setup tag (e.g. orb, level, bull_flag); otherwise looked up from "
                           "the symbol's plan-<SYMBOL>.json")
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

    chart = sub.add_parser("chart", help="write an HTML equity curve")
    chart.add_argument("--log", default="trader-in/performance.json")
    chart.add_argument("--out", default="trader-in/equity-curve.html")
    chart.set_defaults(func=cmd_chart)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
