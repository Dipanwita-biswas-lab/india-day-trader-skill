#!/usr/bin/env python3
"""Sector map and position-concentration check (india-sector).

Nothing in this pack stops a trader from ending up long four stocks that
all move together. india-budget sizes one trade at a time and india-risk
checks one order at a time; neither looks at what sector the other open
positions are already in. This tool builds the map that lets india-risk do
that: NSE's own ind_nifty500list.csv carries each of the NIFTY 500's own
macro-sector label (its "Industry" column: Information Technology,
Financial Services, Oil Gas & Consumable Fuels, ... - the same file
india-scanner already reads for index membership) alongside its symbol.
`build` turns that into trader-in/sector_map.json; once a sector map
exists, india-risk/check.py reads it via --sector-map (default
trader-in/sector_map.json) and blocks a new entry that would push your
same-sector position count at or over "max_positions_per_sector" in
config.json (default 2 - so a 3rd position in one sector is blocked, the
1st and 2nd are not).

Not one of the pack's 11 official skills: added 2026-12-19, lives in
tracked code (this folder), like tools/perflog and tools/regime. No
SKILL.md, not in the plugin manifest, out of tests/test_repo.py's identity
checks.

    sector.py build [--write PATH] [--offline FILE]
    sector.py check --symbol SYM [--portfolio PATH] [--map PATH] [--cap N]

`build` fetches NSE's ind_nifty500list.csv (nsearchives.nseindia.com, the
browser user agent first, the NSE does not answer some script user
agents) and writes {"fetched", "source", "map": {SYMBOL: sector}} to
trader-in/sector_map.json (default). A symbol outside the NIFTY 500 (most
small and micro caps) is simply not in the map; every reader of this file
treats that as "sector unknown", never a guess.

`check` is a standalone, read-only look at one candidate symbol against
your current holdings (trader-in/portfolio.json) and the sector cap,
without building or checking a real order - the same count india-risk
uses, so you can ask "would a 3rd IT buy get blocked" before you even
reach india-budget. It does not block anything itself.

Education and tooling, not financial advice.
"""
import argparse
import csv
import datetime
import io
import json
import os
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; india-day-trader-skill/1.0; +https://github.com/)"
NSE_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Version/17.0 Safari/605.1.15")
NSE_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
NSE_PAUSE = 1.0
SLEEP = time.sleep


class SectorError(Exception):
    pass


def http_get(url, timeout, ua):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def nse_get(url, timeout=60):
    """GET an NSE archive file: the browser UA first, then the pack's own (the archives host
    drops one or the other at times), same as india-scanner's universe builder."""
    last = None
    for n, ua in enumerate((NSE_UA, UA)):
        if n:
            SLEEP(NSE_PAUSE)
        try:
            return http_get(url, timeout, ua)
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            e.close()
        except (urllib.error.URLError, OSError) as e:
            last = str(getattr(e, "reason", e))
    raise SectorError("NSE did not answer for %s (%s). NSE blocks some networks; try again in a "
                      "minute, or download ind_nifty500list.csv in a browser and pass --offline FILE."
                      % (url.rsplit("/", 1)[-1], last))


def _csv_rows(text):
    """CSV text -> (header, rows as dicts), stripped (NSE's headers and values carry stray spaces
    and a BOM sometimes)."""
    rd = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    try:
        hdr = [h.strip() for h in next(rd)]
    except StopIteration:
        return [], []
    rows = [{h: (v or "").strip() for h, v in zip(hdr, r)} for r in rd if r and any(x.strip() for x in r)]
    return hdr, rows


def parse_sector_list(text):
    """ind_nifty500list.csv (Company Name, Industry, Symbol, Series, ISIN Code) -> {SYMBOL: Industry}."""
    hdr, rows = _csv_rows(text)
    if "Symbol" not in hdr or "Industry" not in hdr:
        raise SectorError("not NSE's ind_nifty500list.csv shape (header %s)" % ",".join(hdr)[:60])
    out = {}
    for r in rows:
        sym, sector = r.get("Symbol", "").upper(), r.get("Industry", "")
        if sym and sector:
            out[sym] = sector
    return out


def build_map(offline=None, now=None):
    if offline:
        with open(offline, encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = nse_get(NSE_URL)
    mapping = parse_sector_list(text)
    today = (now or datetime.date.today()).isoformat()
    return {"fetched": today, "source": "ind_nifty500list.csv (NSE, NIFTY 500 membership)",
            "symbols": len(mapping), "map": mapping}


def load_map(path):
    """trader-in/sector_map.json -> {SYMBOL: sector}, or None if the file is missing or unreadable."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        m = doc.get("map")
        return {str(k).upper(): v for k, v in m.items()} if isinstance(m, dict) else None
    except (json.JSONDecodeError, OSError, AttributeError):
        return None


def load_portfolio_symbols(path):
    """trader-in/portfolio.json -> {SYMBOL: shares}, shares > 0 only (long positions; this pack is
    long-only). Missing/unreadable file -> {}, same as a fresh account."""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (json.JSONDecodeError, OSError):
        return {}
    out = {}
    for p in (doc.get("positions") or []):
        sym = str(p.get("ticker") or p.get("symbol") or p.get("tradingsymbol") or "").upper()
        if not sym:
            continue
        n = p.get("shares", p.get("qty", p.get("quantity")))
        if n is None:
            n = sum((l.get("shares") or 0) for l in p.get("lots", []))
        try:
            n = float(n)
        except (TypeError, ValueError):
            n = 0.0
        if n > 1e-9:
            out[sym] = out.get(sym, 0.0) + n
    return out


def concentration(sector_map, held_symbols, candidate, cap):
    """Pure function. sector_map: {SYM: sector} or None. held_symbols: {SYM: shares}, > 0 only.
    candidate: the symbol about to be bought. cap: max positions allowed in one sector (0/None =
    no cap, never blocks). Returns a dict: sector, mates (other held symbols in the same sector),
    at_cap (True if a new position would be at or over the cap)."""
    candidate = str(candidate).upper()
    if sector_map is None:
        return {"sector": None, "reason": "no sector map", "mates": [], "at_cap": False}
    sector = sector_map.get(candidate)
    if sector is None:
        return {"sector": None, "reason": "symbol not in the sector map (outside the NIFTY 500)",
                "mates": [], "at_cap": False}
    mates = sorted(s for s in held_symbols if s != candidate and sector_map.get(s) == sector)
    at_cap = bool(cap) and len(mates) >= cap
    return {"sector": sector, "reason": None, "mates": mates, "at_cap": at_cap, "cap": cap}


def cmd_build(args):
    report = build_map(args.offline)
    if args.write:
        d = os.path.dirname(args.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(args.write, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    sectors = sorted(set(report["map"].values()))
    print("NSE NIFTY 500 sector map: %d symbols across %d sectors (%s)."
          % (report["symbols"], len(sectors), report["source"]))
    for s in sectors:
        n = sum(1 for v in report["map"].values() if v == s)
        print("  %-38s %3d" % (s, n))
    if args.write:
        print("Wrote %s." % args.write)
    return 0


def cmd_check(args):
    sector_map = load_map(args.map)
    held = load_portfolio_symbols(args.portfolio)
    res = concentration(sector_map, held, args.symbol, args.cap)
    sym = args.symbol.upper()
    if res["sector"] is None:
        print("%s: %s. Sector concentration not checked." % (sym, res["reason"]))
        return 0
    print("%s: %s" % (sym, res["sector"]))
    if res["mates"]:
        print("Already holding %d position(s) in %s: %s" % (len(res["mates"]), res["sector"],
                                                              ", ".join(res["mates"])))
    else:
        print("No other current holdings in %s." % res["sector"])
    if res.get("cap"):
        verdict = "AT OR OVER the cap" if res["at_cap"] else "under the cap"
        print("Cap: %d position(s) per sector. A new %s buy is %s (%d of %d)."
              % (res["cap"], sym, verdict, len(res["mates"]) + 1, res["cap"]))
    print("A read-only check: india-risk does the real enforcement on an actual order.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sector map and position-concentration check (india-sector)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="fetch NSE's NIFTY 500 sector list, write the sector map")
    b.add_argument("--write", nargs="?", const="trader-in/sector_map.json", metavar="PATH",
                   help="save the map (default trader-in/sector_map.json)")
    b.add_argument("--offline", metavar="FILE", help="a saved ind_nifty500list.csv (tests, or no network)")
    b.set_defaults(func=cmd_build)

    c = sub.add_parser("check", help="how a candidate symbol's sector compares to your current holdings")
    c.add_argument("--symbol", required=True)
    c.add_argument("--portfolio", default="trader-in/portfolio.json")
    c.add_argument("--map", default="trader-in/sector_map.json")
    c.add_argument("--cap", type=int, default=2, help="max positions allowed in one sector (0 = no cap)")
    c.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except SectorError as e:
        print("sector.py: %s" % e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
