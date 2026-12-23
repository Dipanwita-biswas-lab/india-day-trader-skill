#!/usr/bin/env python3
"""Zerodha charges fetcher (tools/charges).

india-budget and india-timemachine compute round-trip Indian equity charges
(brokerage, STT, exchange transaction charges, SEBI fee, stamp duty, GST)
from a built-in table of Zerodha's published rates. That table only changes
when Zerodha changes it, which it does from time to time (SEBI fee cuts,
exchange fee resets) - the one in this pack before 2026-12-22 had the NSE
transaction charge wrong (0.00297%, the actual rate is 0.00307%). This tool
re-fetches those rates from Zerodha's own page so the hardcoded table does
not go stale and stay wrong unnoticed.

    charges.py fetch                    # fetch and print, do not write
    charges.py fetch --write            # also write trader-in/charges.json (default path)
    charges.py fetch --write PATH --json
    charges.py fetch --offline SAVED.html   # a saved copy of the page (tests, or no network)
    charges.py check                    # is trader-in/charges.json fresh enough to be used?

`fetch` reads the "Equity" table on https://zerodha.com/charges/#tab-equities
(Brokerage, STT/CTT, Transaction charges, GST, SEBI charges, Stamp charges;
the Equity delivery and Equity intraday columns) and writes
{"fetched", "source", "equity_intraday": {...}, "equity_delivery": {...}}
to trader-in/charges.json. india-budget/size.py and
india-timemachine/timemachine.py each read that file automatically (their
own load_charge_rates()): when it exists and is fresh (under
CHARGES_MAX_AGE_DAYS, 100 days - "once every 3 months"), its rates override
the built-in defaults; when it is missing, stale or cannot be read, they
silently fall back to the built-in defaults, so a network hiccup here never
breaks sizing or simulation.

If Zerodha's page layout changes enough that a row this pack needs cannot be
found, `fetch` refuses and writes nothing - it never guesses a rate or
writes a half-parsed file. `check` (and the 9:50 AM scheduled task) is what
notices the file has gone stale and should re-run `fetch --write`.

Not one of the pack's 11 official skills: added 2026-12-22, lives in
tracked code (this folder), like tools/perflog, tools/regime, tools/sector
and tools/autopilot. No SKILL.md, not in the plugin manifest, out of
tests/test_repo.py's identity checks. Standard library only.

Education and tooling, not financial advice.
"""
import argparse
import datetime
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request

URL = "https://zerodha.com/charges/"
SOURCE = URL + "#tab-equities"
DEFAULT_OUT = os.path.join("trader-in", "charges.json")
MAX_AGE_DAYS = 100           # "once every 3 months"
UA = "Mozilla/5.0 (compatible; india-day-trader-skill/1.0; +https://github.com/)"

# The Equity table's row labels (left column) this pack needs, and the short key each becomes.
ROW_LABELS = {
    "Brokerage": "brokerage",
    "STT/CTT": "stt",
    "Transaction charges": "txn",
    "GST": "gst",
    "SEBI charges": "sebi",
    "Stamp charges": "stamp",
}


class ChargesError(Exception):
    pass


def fetch_page(url=URL, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as e:
        raise ChargesError("could not fetch %s: %s" % (url, e))
    except TimeoutError:
        raise ChargesError("timed out fetching %s" % url)


def cell_text(cell_html):
    """One <td>...</td> body -> plain text: tags dropped, entities unescaped, whitespace collapsed."""
    t = re.sub(r"<[^>]+>", " ", cell_html)
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


def parse_equity_table(page_html):
    """page HTML -> {row_key: [delivery_text, intraday_text, futures_text, options_text]} from
    the Equity table (<div class="section" id="equities">...), labelled Equity delivery / Equity
    intraday / F&O - Futures / F&O - Options. Raises ChargesError, and writes nothing, if the
    table or a row this pack needs is missing: never guesses a rate."""
    m = re.search(r'<div class="section"[^>]*\bid="equities"[^>]*>(.*?)<div class="section', page_html, re.S)
    if not m:
        raise ChargesError('could not find the Equity table (id="equities") on the page: '
                           "the page layout may have changed")
    section = m.group(1)
    rows = {}
    for row_m in re.finditer(r"<tr[^>]*>(.*?)</tr>", section, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row_m.group(1), re.S)
        if len(cells) < 3:
            continue
        key = ROW_LABELS.get(cell_text(cells[0]))
        if key:
            rows[key] = [cell_text(c) for c in cells[1:]]
    missing = [label for label, key in ROW_LABELS.items() if key not in rows]
    if missing:
        raise ChargesError("the Equity table is missing row(s) this pack needs: %s "
                           "(the page layout may have changed)" % ", ".join(missing))
    return rows


def pct(text, which=0):
    """The which'th N% in text, as a fraction: "0.03% or Rs. 20" -> 0.0003."""
    m = re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*%", text)
    if len(m) <= which:
        raise ChargesError("no %% found in %r" % text)
    return float(m[which]) / 100.0


def rupees(text):
    """The first rupee amount in text: "Rs. 20/executed order" -> 20.0, "\u20b910 / crore" -> 10.0."""
    m = re.search(r"(?:Rs\.?|\u20b9)\s*([0-9][0-9,.]*)", text)
    if not m:
        raise ChargesError("no rupee amount found in %r" % text)
    return float(m.group(1).replace(",", ""))


def exch_rate(text, exch):
    """"NSE: 0.00307% BSE: 0.00375%" -> the named exchange's rate, as a fraction."""
    m = re.search(exch + r":\s*([0-9.]+)\s*%", text)
    if not m:
        raise ChargesError("no %s rate found in %r" % (exch, text))
    return float(m.group(1)) / 100.0


def build_rates(rows):
    """Parsed Equity table rows -> {"equity_intraday": {...}, "equity_delivery": {...}} in the
    same units india-budget/size.py's and india-timemachine/timemachine.py's charges() use
    (fractions, not percent; a flat rupee cap or fee as a plain rupee number)."""
    brok_d, brok_i = rows["brokerage"][0], rows["brokerage"][1]
    stt_d, stt_i = rows["stt"][0], rows["stt"][1]
    txn_d, txn_i = rows["txn"][0], rows["txn"][1]
    gst_d, gst_i = rows["gst"][0], rows["gst"][1]
    sebi_d, sebi_i = rows["sebi"][0], rows["sebi"][1]
    stamp_d, stamp_i = rows["stamp"][0], rows["stamp"][1]
    return {
        "equity_intraday": {
            "brokerage_rate": pct(brok_i), "brokerage_cap": rupees(brok_i),
            "stt_rate_sell": pct(stt_i),
            "nse_txn_rate": exch_rate(txn_i, "NSE"), "bse_txn_rate": exch_rate(txn_i, "BSE"),
            "sebi_rate": rupees(sebi_i) / 1.0e7, "stamp_rate_buy": pct(stamp_i),
            "gst_rate": pct(gst_i),
        },
        "equity_delivery": {
            # Zerodha equity delivery brokerage is zero (no %/Rs to parse on "Zero Brokerage"),
            # and charges() never looks these two up for a delivery trade anyway.
            "brokerage_rate": 0.0, "brokerage_cap": 0.0,
            "stt_rate_both": pct(stt_d),
            "nse_txn_rate": exch_rate(txn_d, "NSE"), "bse_txn_rate": exch_rate(txn_d, "BSE"),
            "sebi_rate": rupees(sebi_d) / 1.0e7, "stamp_rate_buy": pct(stamp_d),
            "gst_rate": pct(gst_d),
        },
    }


def diff_rates(old, new):
    """[(path, old_value, new_value), ...] for every leaf that changed between two rates docs.
    old=None means there is no previous fetch to compare against: nothing is reported as
    "changed" (there is nothing it changed from)."""
    if old is None:
        return []
    out = []
    for key in ("equity_intraday", "equity_delivery"):
        o, n = old.get(key) or {}, new.get(key) or {}
        for field in sorted(set(o) | set(n)):
            if o.get(field) != n.get(field):
                out.append(("%s.%s" % (key, field), o.get(field), n.get(field)))
    return out


def cmd_fetch(a):
    page = read_text(a.offline) if a.offline else fetch_page()
    rows = parse_equity_table(page)
    rates = build_rates(rows)
    doc = dict(rates, fetched=(a.now or datetime.date.today().isoformat()), source=SOURCE)
    old = None
    if a.write and os.path.exists(a.write):
        try:
            with open(a.write, encoding="utf-8") as fh:
                old = json.load(fh)
        except (OSError, ValueError):
            old = None
    changes = diff_rates(old, doc)
    if a.json:
        print(json.dumps(dict(doc, changes=[{"field": f, "old": o, "new": n} for f, o, n in changes]),
                         indent=2, ensure_ascii=False))
    else:
        print("Zerodha equity charges, fetched %s (%s):" % (doc["fetched"], doc["source"]))
        for key in ("equity_intraday", "equity_delivery"):
            print("  %s: %s" % (key, ", ".join("%s=%s" % (f, v) for f, v in sorted(doc[key].items()))))
        if old is None:
            print("No previous %s to compare against." % (a.write or DEFAULT_OUT))
        elif not changes:
            print("No change from the last fetch (%s)." % old.get("fetched", "unknown date"))
        else:
            print("Changed since the last fetch (%s):" % old.get("fetched", "unknown date"))
            for field, o, n in changes:
                print("  %s: %s -> %s" % (field, o, n))
    if a.write:
        d = os.path.dirname(a.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        print("Wrote %s." % a.write)
    return 0


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def cmd_check(a):
    path = a.path
    if not os.path.exists(path):
        print("%s does not exist: india-budget and india-timemachine are using the built-in charge "
              "rates. Run `charges.py fetch --write` to start tracking Zerodha's published rates." % path)
        return 1
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        fetched = datetime.date.fromisoformat(doc["fetched"])
    except (OSError, ValueError, KeyError, TypeError):
        print("%s is not a valid charges file: india-budget and india-timemachine will fall back to "
              "the built-in charge rates. Run `charges.py fetch --write` to fix it." % path)
        return 1
    age = (datetime.date.today() - fetched).days
    if age > MAX_AGE_DAYS:
        print("%s was fetched %s, %d days ago (over the %d-day limit): india-budget and "
              "india-timemachine are using the built-in charge rates until it is refreshed. Run "
              "`charges.py fetch --write`." % (path, doc["fetched"], age, MAX_AGE_DAYS))
        return 1
    print("%s was fetched %s, %d day(s) ago: in use (refresh after %d days)." % (
        path, doc["fetched"], age, MAX_AGE_DAYS))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Zerodha charges fetcher (tools/charges).")
    sub = ap.add_subparsers(dest="cmd")

    f = sub.add_parser("fetch", help="fetch Zerodha's published equity charges")
    f.add_argument("--write", nargs="?", const=DEFAULT_OUT, metavar="PATH",
                   help="write the result (default %s)" % DEFAULT_OUT)
    f.add_argument("--offline", metavar="FILE", help="a saved copy of the charges page (tests, or no network)")
    f.add_argument("--now", help="pretend today is this date (YYYY-MM-DD), for tests")
    f.add_argument("--json", action="store_true")

    c = sub.add_parser("check", help="is the written charges file fresh enough to be used?")
    c.add_argument("--path", default=DEFAULT_OUT)

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"fetch": cmd_fetch, "check": cmd_check}[a.cmd](a)
    except ChargesError as e:
        print("charges.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
