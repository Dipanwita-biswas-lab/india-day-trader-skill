#!/usr/bin/env python3
"""Market-regime filter: NIFTY 50's own trend and India VIX's own level (india-regime).

india-scanner finds breakouts one stock at a time; it never looks at the index
the stock trades inside. A long breakout fired while NIFTY itself is falling,
or while India VIX is elevated enough to blow through a normal stop, is a
different trade from the same breakout on a calm, rising day - the setup can
be identical and the odds still not be. This tool reads NIFTY 50's (^NSEI) and
India VIX's (^INDIAVIX) own free Yahoo charts and says, in plain terms, which
kind of day it is, so that is a question you ask once before scanning, not
something india-scanner or india-entry answer for you.

Not one of the pack's 11 official skills: added 2026-12-19, lives in tracked
code (this folder), like tools/perflog. No SKILL.md, not in the plugin
manifest, out of tests/test_repo.py's identity checks.

    regime.py check [--write] [--json] [--or-minutes 15]

`check` fetches ~6 months of NIFTY 50 and India VIX daily closes (free,
Yahoo, can lag - the same v8 chart endpoint and query1/query2 retry the rest
of the pack uses), works out NIFTY's trend from its close against its own
20-day and 50-day averages, and VIX's level against both a commonly-cited
band and its own 20-day average, and combines the two into one regime label
and a plain note. `--write` saves it to trader-in/regime.json (default);
`--offline-nifty FILE` / `--offline-vix FILE` read a saved v8 chart JSON
instead of the network (what the tests use).

This is a lens, not a rule: it does not block anything by itself (india-risk
still decides pass/block on each order), and NIFTY or VIX can reverse the
same session this says to trade. Read it alongside the scan, not instead of
it. Education and tooling, not financial advice.
"""
import argparse
import datetime
import json
import os
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; india-day-trader-skill/1.0; +https://github.com/)"
YAHOO_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
BACKOFF = 5.0
SLEEP = time.sleep

TICKERS = {"nifty50": "%5ENSEI", "vix": "%5EINDIAVIX"}

# India VIX has no fixed "normal" the way a law would set one, and the range it has
# traded in has drifted across years; these are the bands commonly cited for it in
# practice, not a universal constant. The tool also reports VIX against its own
# 20-day average so a number outside these bands is never the only word on it.
VIX_BANDS = [(13.0, "calm"), (18.0, "normal"), (25.0, "elevated")]  # else "high"


class RegimeError(Exception):
    pass


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def yahoo_get(path):
    """GET a Yahoo Finance path. query1 first, query2 on a 429 or 5xx, and one
    more round after BACKOFF seconds if a 429 was seen. 4xx other than 429 is final."""
    last = "no answer"
    for attempt in (0, 1):
        saw_429 = False
        for host in YAHOO_HOSTS:
            try:
                return http_get(host + path)
            except urllib.error.HTTPError as e:
                last = "HTTP %d" % e.code
                try:
                    body = e.read().decode("utf-8", "replace") if 400 <= e.code < 500 and e.code != 429 else ""
                except Exception:
                    body = ""
                finally:
                    e.close()
                if e.code == 429:
                    saw_429 = True
                    continue
                if e.code >= 500:
                    continue
                if body.strip().startswith("{"):
                    return body  # Yahoo's JSON error ("No data found"), parsed by the caller
                raise RegimeError("Yahoo answered %s for %s" % (last, path.split("?")[0]))
            except (urllib.error.URLError, OSError) as e:
                last = str(getattr(e, "reason", e))
                continue
        if attempt == 0 and saw_429:
            SLEEP(BACKOFF)
            continue
        break
    raise RegimeError("Yahoo answered %s for %s" % (last, path.split("?")[0]))


def chart_path(ticker, rng="6mo", interval="1d"):
    return "/v8/finance/chart/%s?range=%s&interval=%s" % (ticker, rng, interval)


def fetch_chart(name, ticker, offline=None):
    """name: "NIFTY 50" or "India VIX", for error messages. Returns the parsed v8 chart dict."""
    if offline:
        with open(offline, encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = yahoo_get(chart_path(ticker))
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        raise RegimeError("%s: Yahoo's answer was not JSON" % name)
    err = (doc.get("chart") or {}).get("error")
    if err:
        raise RegimeError("%s: Yahoo says %s" % (name, err.get("description") or err.get("code")))
    results = (doc.get("chart") or {}).get("result")
    if not results:
        raise RegimeError("%s: no chart in Yahoo's answer" % name)
    return results[0]


def daily_closes(chart):
    """[(date, close)] oldest first, null closes dropped (a market holiday Yahoo still lists)."""
    ts = chart.get("timestamp") or []
    closes = ((chart.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    out = []
    for t, c in zip(ts, closes):
        if c is not None:
            out.append((datetime.date.fromtimestamp(t), float(c)))
    out.sort(key=lambda p: p[0])
    return out


def sma(values, n):
    return round(sum(values[-n:]) / n, 2) if len(values) >= n else None


def pct(a, b):
    return round((a / b - 1) * 100, 2) if b else None


def up_days(closes, n):
    """How many of the last n session-over-session moves (not counting the first close
    in the window) were up, out of how many moves there were to judge."""
    window = closes[-(n + 1):]
    moves = [window[i] > window[i - 1] for i in range(1, len(window))]
    return sum(moves), len(moves)


def vix_band(level):
    for top, label in VIX_BANDS:
        if level < top:
            return label
    return "high"


def nifty_view(closes, as_of):
    """closes: [close] oldest first, >= 2 bars. Pure function -> a dict, no network."""
    if len(closes) < 2:
        raise RegimeError("NIFTY 50: fewer than 2 daily closes, cannot read a trend")
    last = closes[-1]
    s20, s50 = sma(closes, 20), sma(closes, 50)
    u5, n5 = up_days(closes, 5)
    u10, n10 = up_days(closes, 10)
    if s20 is not None and s50 is not None and last > s20 > s50:
        trend = "uptrend"
    elif s20 is not None and s50 is not None and last < s20 < s50:
        trend = "downtrend"
    else:
        trend = "choppy"
    short = "short of %d sessions for the %s-day average" % (
        (20 if s20 is None else 50) - len(closes), "20" if s20 is None else "50")
    return {
        "as_of": as_of.isoformat(), "last_close": round(last, 2),
        "chg_1d_pct": pct(last, closes[-2]) if len(closes) >= 2 else None,
        "chg_5d_pct": pct(last, closes[-6]) if len(closes) >= 6 else None,
        "chg_20d_pct": pct(last, closes[-21]) if len(closes) >= 21 else None,
        "sma20": s20, "sma50": s50,
        "vs_sma20_pct": pct(last, s20) if s20 else None,
        "vs_sma50_pct": pct(last, s50) if s50 else None,
        "up_days_of_5": "%d/%d" % (u5, n5) if n5 else None,
        "up_days_of_10": "%d/%d" % (u10, n10) if n10 else None,
        "trend": trend, "trend_note": None if (s20 and s50) else short,
        "bars": len(closes),
    }


def vix_view(closes, as_of):
    if not closes:
        raise RegimeError("India VIX: no daily closes")
    last = closes[-1]
    avg20 = sma(closes, 20)
    return {
        "as_of": as_of.isoformat(), "last": round(last, 2),
        "chg_1d_pct": pct(last, closes[-2]) if len(closes) >= 2 else None,
        "avg20": avg20, "vs_avg20_pct": pct(last, avg20) if avg20 else None,
        "band": vix_band(last), "bars": len(closes),
    }


def classify(n, v):
    """(n, v) the nifty_view / vix_view dicts -> (regime, note). Plain, not a rule: this
    is a lens on the day, india-risk still passes or blocks each order on its own terms."""
    trend, band = n["trend"], v["band"]
    volatile = band in ("elevated", "high")
    if trend == "uptrend":
        if volatile:
            return "uptrend-volatile", (
                "NIFTY is trending up (close above both its 20- and 50-day averages), but India VIX is "
                "%s (%.2f, %s its own 20-day average): a breakout can still work, but a normal-width stop "
                "is more likely to get run through on a volatile day. Consider a wider stop or a smaller "
                "size, not a tighter one." % (band, v["last"],
                                              "above" if (v["vs_avg20_pct"] or 0) > 0 else "near or below"))
        return "uptrend-calm", (
            "NIFTY is trending up and India VIX is %s (%.2f): the kind of day long breakouts are built "
            "for. Still each stock's own setup and circuit limits decide the trade." % (band, v["last"]))
    if trend == "downtrend":
        return "downtrend", (
            "NIFTY is trending down (close below both its 20- and 50-day averages): most long breakouts "
            "fail more often into a falling index, SEBI's own study on intraday losses notwithstanding. "
            "This pack is long-only, so there is no short to take either; standing aside is itself a "
            "position." + (" India VIX is also %s (%.2f)." % (band, v["last"]) if volatile else ""))
    return "choppy", (
        "NIFTY is not clearly trending either way (its close, 20-day and 50-day averages are not lined "
        "up): breakouts in a sideways index round-trip more often than they run. Favor the setups with "
        "real volume behind them over the marginal ones today." + (
            " India VIX is %s (%.2f), adding to the case for caution." % (band, v["last"]) if volatile else ""))


def build_report(nifty_chart, vix_chart, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    as_of = now.date()
    n = nifty_view([c for _, c in daily_closes(nifty_chart)], as_of)
    v = vix_view([c for _, c in daily_closes(vix_chart)], as_of)
    regime, note = classify(n, v)
    return {"as_of": as_of.isoformat(), "source": "Yahoo (^NSEI, ^INDIAVIX), free, can lag",
            "nifty50": n, "india_vix": v, "regime": regime, "note": note}


def _fmt_pct(x):
    return "n/a" if x is None else "%+.2f%%" % x


def describe(report):
    n, v = report["nifty50"], report["india_vix"]
    lines = [
        "Market regime as of %s (%s)" % (report["as_of"], report["source"]),
        "NIFTY 50: %s, 1d %s, 5d %s, 20d %s | vs 20d avg %s, vs 50d avg %s | up %s of last 5, %s of last 10"
        % (n["last_close"], _fmt_pct(n["chg_1d_pct"]), _fmt_pct(n["chg_5d_pct"]), _fmt_pct(n["chg_20d_pct"]),
           _fmt_pct(n["vs_sma20_pct"]), _fmt_pct(n["vs_sma50_pct"]),
           n["up_days_of_5"] or "n/a", n["up_days_of_10"] or "n/a"),
        "  Trend: %s%s" % (n["trend"], " (%s)" % n["trend_note"] if n["trend_note"] else ""),
        "India VIX: %s, 1d %s | 20d avg %s (%s vs it) | band: %s"
        % (v["last"], _fmt_pct(v["chg_1d_pct"]), v["avg20"] if v["avg20"] is not None else "n/a",
           _fmt_pct(v["vs_avg20_pct"]), v["band"]),
        "", "Regime: %s" % report["regime"], report["note"],
        "", "A lens, not a rule: india-risk still checks every order on its own terms. "
            "Education and tooling, not financial advice.",
    ]
    return lines


def cmd_check(args):
    now = None
    if args.now:
        now = datetime.datetime.strptime(args.now, "%Y-%m-%d")
    nifty_chart = fetch_chart("NIFTY 50", TICKERS["nifty50"], args.offline_nifty)
    vix_chart = fetch_chart("India VIX", TICKERS["vix"], args.offline_vix)
    report = build_report(nifty_chart, vix_chart, now)
    if args.write:
        d = os.path.dirname(args.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(args.write, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for line in describe(report):
            print(line)
        if args.write:
            print("\nWrote %s." % args.write)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Market-regime filter: NIFTY 50's trend, India VIX's level (india-regime)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    chk = sub.add_parser("check", help="fetch NIFTY 50 and India VIX, print the regime")
    chk.add_argument("--write", nargs="?", const="trader-in/regime.json", metavar="PATH",
                      help="save the report (default trader-in/regime.json)")
    chk.add_argument("--json", action="store_true")
    chk.add_argument("--offline-nifty", metavar="FILE", help="a saved Yahoo v8 chart JSON for ^NSEI (tests)")
    chk.add_argument("--offline-vix", metavar="FILE", help="a saved Yahoo v8 chart JSON for ^INDIAVIX (tests)")
    chk.add_argument("--now", metavar="YYYY-MM-DD", help="pretend it is this date (tests)")
    chk.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except RegimeError as e:
        print("regime.py: %s" % e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
