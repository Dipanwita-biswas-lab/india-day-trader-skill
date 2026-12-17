#!/usr/bin/env python3
"""Opening Range Breakout algo + dashboard for india-orb. Standard library only (Python 3.9+).

This tool never talks to a broker and never calls Dhan's API itself. Like
india-entry and india-broker, it reads whatever Claude saved from a
connected broker MCP (Dhan is the one this was built for) and, for orders,
prints the exact fields for Claude to pass to that MCP's order tool; it
records the result only once Claude reports it back. With no broker file it
falls back to free Yahoo 1-minute bars for the signal (index data only:
Yahoo has no option prices, so paper fills still need a broker price).

    python3 orb.py check                                    # advance today's algo one step
    python3 orb.py check --broker-bars nifty-1m.json --write
    python3 orb.py check --broker-chain chain.json --broker-expiry expiry.json --write
    python3 orb.py fill --leg entry --price 142.35 --order-id 1234567890 --write
    python3 orb.py config show
    python3 orb.py config set --buffer 40 --exit-time 15:15 --lots 2 --expiry next_week
    python3 orb.py mode show
    python3 orb.py mode set live --confirm "yes, go live"
    python3 orb.py trades
    python3 orb.py dashboard --write
    python3 orb.py serve --port 8787

The 8 rules (yours, not a default): 1-minute candles. Opening range = the
high and low from 09:15 for --or-minutes (default 30, i.e. 09:15-09:45). Buy
line = range high + buffer% of the range; sell line = range low - buffer% of
the range (default buffer 40%). A trade is taken only when a candle CLOSES
beyond a line; you enter at the OPEN of the next candle. Stop-loss is the
other side of the range (default: the opening range's own high/low -
"range_edge" below; "opposite_line" uses the other trigger line instead) and
never moves; there is no target. One trade a day; no new trade after
--no-new-trade-after (default 15:00). Exit when the stop-loss hits, or at
--exit-time (default 15:15), whichever first. 1.5 index points of cost
(--cost-points) are charged against every trade's point P&L.

Signal source is the NIFTY 50 INDEX (^NSEI on Yahoo), not a stock. A bullish
breakout buys the at-the-money (ATM) Call; a bearish breakdown buys the ATM
Put; this week's weekly expiry by default (config "expiry_mode": "next_week"
picks next week's instead). The option is exited (sold to close) when the
INDEX hits the stop-loss level, or at the exit time. Long options only: this
tool never sells (writes) an option naked and never shorts the index.

Paper trade is the default ("paper": true in trader-in/orb/config.json).
Paper fills still use a real Dhan price (from --broker-chain / --broker-ltp
/ --premium) so the simulation is realistic, but nothing is ever sent to
Dhan in paper mode. Switching to live needs an explicit confirm phrase on
the command line (`mode set live --confirm "..."`) or, on the dashboard, a
two-step click-then-confirm; going back to paper never needs confirming.
Once live, `check` never places an order itself: it prints the exact order
Claude should pass to your Dhan MCP's order tool (keep that tool set to
"Needs approval", never "Always allow") and waits for `fill` to record what
actually happened.

trader-in/orb/config.json   settings panel: paper, or_minutes, buffer_pct, stop_loss_mode,
                            exit_time, no_new_trade_after, lots, lot_size, strike_step,
                            expiry_mode, expiry_weekday (fallback only), cost_points,
                            product_type, order_type
trader-in/orb/day-<date>.json   today's full state: range, lines, signal, entry, stop,
                            exit, the option, and any fill recorded for it
trader-in/orb/trades.json  append-only log of every completed trade, every day
trader-in/holidays.json    the NSE holiday cache (shared shape with the other skills)
trader-in/orb/dashboard.html   written by `dashboard --write`

Exit codes: check/fill 0 on success, 1 on a usage or data error.
"""

import argparse
import datetime
import http.server
import json
import os
import re
import secrets
import socketserver
import sys
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; india-day-trader-skill/1.0; +https://github.com/)"
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130 Safari/537.36")
HOSTS = ("query1", "query2")
BACKOFF = 5.0
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
IST_OFFSET = datetime.timedelta(hours=5, minutes=30)
EPOCH = datetime.datetime(1970, 1, 1)
OPEN_T = datetime.time(9, 15)
CLOSE_T = datetime.time(15, 30)
HOLIDAY_URL = "https://www.nseindia.com/api/holiday-master?type=trading"
HOLIDAY_CACHE = "trader-in/holidays.json"
NSE_COOKIE_PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading"
HOLIDAY_MAX_AGE = 7 * 86400
CONFIG_PATH = "trader-in/orb/config.json"
DAY_DIR = "trader-in/orb"
TRADES_PATH = "trader-in/orb/trades.json"
MODE_PENDING_PATH = "trader-in/orb/.mode_pending.json"
MODE_CONFIRM_TTL = 300   # seconds a dashboard "go live" click stays open for its confirm

# NSE capital-market trading holidays 2026 (same list used by the other skills in this pack).
# The live list from nseindia.com, cached in trader-in/holidays.json, is merged on top of this.
NSE_HOLIDAYS = {
    "2026-01-15": "NSE trading holiday", "2026-01-26": "Republic Day", "2026-02-15": "Mahashivratri",
    "2026-03-03": "Holi", "2026-03-21": "Id-ul-Fitr (Ramzan Id)", "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti", "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti", "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id", "2026-06-26": "Muharram", "2026-08-15": "Independence Day",
    "2026-09-14": "Ganesh Chaturthi", "2026-10-02": "Mahatma Gandhi Jayanti", "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan (Muhurat trading session only)", "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Guru Nanak Jayanti", "2026-12-25": "Christmas",
}
CALENDAR_YEARS = {2026}

DEFAULT_CONFIG = {
    "paper": True,
    "underlying": "NIFTY",
    "or_start": "09:15",
    "or_minutes": 30,
    "buffer_pct": 40.0,
    "stop_loss_mode": "range_edge",     # "range_edge" (the opening range's own high/low) or "opposite_line"
    "exit_time": "15:15",
    "no_new_trade_after": "15:00",
    "lots": 1,
    "lot_size": None,                   # NSE revises this; set it, or pass it via --broker-chain / --lot-size
    "strike_step": 50,
    "expiry_mode": "this_week",         # or "next_week"
    "expiry_weekday": 1,                # fallback only (0=Mon..6=Sun); a --broker-expiry file always wins
    "cost_points": 1.5,
    "product_type": "INTRADAY",
    "order_type": "MARKET",
}
STOP_MODES = ("range_edge", "opposite_line")
EXPIRY_MODES = ("this_week", "next_week")


class OrbError(Exception):
    pass


# ---------------------------------------------------------------- time

def to_ist(utc):
    return utc.replace(tzinfo=None) + IST_OFFSET


def ist_to_utc(local):
    return local.replace(tzinfo=None) - IST_OFFSET


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=ts)


def ts_of(utc):
    return int((utc - EPOCH).total_seconds())


def iso(utc):
    return to_ist(utc).replace(microsecond=0).isoformat() + "+05:30"


def parse_now(text):
    if not text:
        return utc_now()
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise OrbError("--now wants a time like \"2026-10-19 09:50\" (IST) or ...Z (UTC)")
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_hhmm(text, what):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise OrbError("%s wants an India time like 15:15, not %r" % (what, text))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def hm(t):
    return "%02d:%02d" % (t.hour, t.minute)


def short(t):
    return "%d:%02d" % (t.hour, t.minute)


def ampm(t):
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def r2(x):
    return None if x is None else round(float(x), 2) + 0.0


def inr(x):
    v = round(float(x), 2) + 0.0
    sign = "-" if v < 0 else ""
    whole, frac = ("%.2f" % abs(v)).split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return "%s\u20b9%s.%s" % (sign, whole, frac)


# ---------------------------------------------------------------- the NSE calendar

def _parse_day(text):
    s = str(text).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def holidays_from_doc(doc):
    out = {}
    if isinstance(doc, dict):
        items = doc.get("holidays")
        if items is None:
            items = doc.get("CM")
        if items is None:
            items = []
    else:
        items = doc
    if isinstance(items, dict):
        items = [{"date": k, "name": v} for k, v in items.items()]
    for it in items or []:
        if isinstance(it, str):
            d, name = _parse_day(it), "NSE trading holiday"
        elif isinstance(it, dict):
            d = _parse_day(it.get("date") or it.get("tradingDate") or "")
            name = it.get("name") or it.get("description") or "NSE trading holiday"
        else:
            continue
        if d:
            out[d] = str(name).strip()
    return out


def _nse_session_get(url, timeout=15):
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.open(urllib.request.Request(NSE_COOKIE_PAGE, headers={
        "User-Agent": BROWSER_UA, "Accept": "text/html"}), timeout=timeout).read()
    time.sleep(1.0)
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "application/json",
                                                "Referer": "https://www.nseindia.com/"})
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_nse_holidays():
    try:
        doc = json.loads(_nse_session_get(HOLIDAY_URL))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise OrbError("NSE's holiday list did not load (%s)" % (e,))
    days = holidays_from_doc(doc)
    if not days:
        raise OrbError("NSE's holiday list came back empty")
    return days


def load_holidays(path=HOLIDAY_CACHE, fetch=True, now_utc=None):
    cached, age = {}, None
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                cached = holidays_from_doc(json.load(fh))
            age = time.time() - os.path.getmtime(path)
        except (OSError, ValueError):
            cached = {}
    note = ""
    if fetch and (not cached or age is None or age > HOLIDAY_MAX_AGE):
        try:
            live = fetch_nse_holidays()
            cached = live
            if path:
                write_json(path, {"created_by": "india-orb", "source": HOLIDAY_URL,
                                   "fetched_at": iso(now_utc or utc_now()), "holidays": live})
        except OrbError as e:
            note = "%s: using the built-in 2026 list" % e
        except OSError:
            pass
    NSE_HOLIDAYS.update(cached)
    for d in cached:
        CALENDAR_YEARS.add(int(d[:4]))
    return note


def trading_day(d):
    if d.weekday() >= 5:
        return False, "weekend"
    name = NSE_HOLIDAYS.get(d.isoformat())
    if name:
        return False, "NSE holiday: " + name
    return True, ""


def next_trading_day(d):
    nd = d + datetime.timedelta(days=1)
    for _ in range(15):
        if trading_day(nd)[0]:
            return nd
        nd += datetime.timedelta(days=1)
    return None


# ---------------------------------------------------------------- Yahoo (fallback data: an index or any NSE stock)

# Yahoo tickers for the underlyings this pack knows as indices; anything else is treated as an NSE
# equity symbol (SYMBOL.NS), the same convention the other skills in this pack use.
INDEX_YAHOO = {"NIFTY": "%5ENSEI", "BANKNIFTY": "%5ENSEBANK", "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
               "MIDCPNIFTY": "NIFTY_MID_SELECT.NS", "SENSEX": "%5EBSESN"}


def yahoo_symbol(underlying):
    u = str(underlying).strip().upper()
    if u in INDEX_YAHOO:
        return INDEX_YAHOO[u]
    return "%s.NS" % u


def _open_url(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def yahoo_get(path):
    last = "no answer"
    for host in HOSTS:
        url = "https://%s.finance.yahoo.com%s" % (host, path)
        for attempt in (0, 1):
            try:
                return _open_url(url)
            except urllib.error.HTTPError as e:
                code = e.code
                e.close()
                last = "HTTP %d" % code
                if code == 429 and attempt == 0:
                    time.sleep(BACKOFF)
                    continue
                if code == 429 or code >= 500:
                    break
                raise OrbError("Yahoo answered HTTP %d for %s" % (code, url.split("?")[0]))
            except urllib.error.URLError as e:
                last = "could not connect: %s" % (e.reason,)
                break
            except OSError as e:
                last = "network error: %s" % (e,)
                break
    raise OrbError("Yahoo did not answer (%s on query1 and query2): wait a minute and try again" % last)


def parse_yahoo_chart(text, underlying="NIFTY"):
    try:
        data = json.loads(text)
        res = data["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        raise OrbError("Yahoo returned something unexpected for %s" % underlying)
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise OrbError("Yahoo has no data for %s: %s" % (underlying, err.get("description") or "unknown"))
    r = res[0] or {}
    meta = r.get("meta") or {}
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0] or {}

    def at(key, i):
        arr = q.get(key) or []
        return arr[i] if i < len(arr) else None

    bars = []
    for i, t in enumerate(r.get("timestamp") or []):
        c = at("close", i)
        if t is None or c is None:
            continue
        o, h, lo = at("open", i), at("high", i), at("low", i)
        bars.append({"t": int(t), "o": float(c if o is None else o), "h": float(c if h is None else h),
                     "l": float(c if lo is None else lo), "c": float(c), "v": int(at("volume", i) or 0)})
    return {"source": "yahoo", "bars": bars, "data_time": meta.get("regularMarketTime")}


def fetch_yahoo_bars(underlying="NIFTY"):
    ysym = yahoo_symbol(underlying)
    return parse_yahoo_chart(yahoo_get("/v8/finance/chart/%s?range=1d&interval=1m" % ysym), underlying)


# ---------------------------------------------------------------- broker (Dhan) bars, LTP, option chain, expiry

def _epoch_of(v):
    """An epoch second, or an ISO/date string (IST if it has no offset), -> epoch seconds."""
    if isinstance(v, (int, float)):
        v = float(v)
        return int(v / 1000 if v > 10_000_000_000 else v)   # Dhan sometimes sends milliseconds
    dt = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone(IST_OFFSET))
    return int((dt - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)).total_seconds())


def broker_candles(doc):
    """A saved Dhan (or any broker MCP's) intraday-candle answer -> list of {t,o,h,l,c,v}, or None
    if the shape is not recognised. Accepts Dhan's v2 columnar shape
    ({"open":[...],"high":[...],"low":[...],"close":[...],"volume":[...],"timestamp":[...]}, maybe
    under "data"), Kite's list-of-candle shape ([{"date","open","high","low","close","volume"}], maybe
    under "data"), and a plain list of [time, o, h, l, c, v] rows."""
    if isinstance(doc, dict) and isinstance(doc.get("data"), (dict, list)):
        doc = doc["data"]
    if isinstance(doc, dict) and "timestamp" in doc and "close" in doc:
        ts = doc.get("timestamp") or []
        out = []
        for i, t in enumerate(ts):
            try:
                c = doc["close"][i]
            except (IndexError, KeyError, TypeError):
                continue
            if c is None:
                continue

            def at(key):
                arr = doc.get(key) or []
                return arr[i] if i < len(arr) else None

            o, h, lo = at("open"), at("high"), at("low")
            out.append({"t": _epoch_of(t), "o": float(c if o is None else o), "h": float(c if h is None else h),
                        "l": float(c if lo is None else lo), "c": float(c), "v": int(at("volume") or 0)})
        return out
    if isinstance(doc, list):
        out = []
        for c in doc:
            if isinstance(c, list) and len(c) >= 5:
                c = {"t": c[0], "o": c[1], "h": c[2], "l": c[3], "c": c[4], "v": c[5] if len(c) > 5 else 0}
            if not isinstance(c, dict):
                return None
            t = c.get("t") if "t" in c else (c.get("date") or c.get("time") or c.get("timestamp"))
            if t is None or c.get("close") is None and c.get("c") is None:
                continue
            close = c["close"] if "close" in c else c["c"]
            out.append({"t": _epoch_of(t), "o": float(c.get("open", c.get("o", close))),
                        "h": float(c.get("high", c.get("h", close))), "l": float(c.get("low", c.get("l", close))),
                        "c": float(close), "v": int(c.get("volume", c.get("v", 0)) or 0)})
        return out
    return None


def load_broker_bars(paths):
    by_t, saved = {}, None
    for p in paths:
        try:
            with open(p, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as e:
            raise OrbError("could not read the broker file %s: %s" % (p, e))
        candles = broker_candles(doc)
        if candles is None:
            raise OrbError("%s is not a recognised broker candle shape (Dhan intraday, or a Kite-like "
                            "list of candles)" % p)
        m = int(os.path.getmtime(p))
        saved = m if saved is None else max(saved, m)
        for c in candles:
            by_t[c["t"]] = c
    bars = [by_t[t] for t in sorted(by_t)]
    return {"source": "broker", "bars": bars, "data_time": saved}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def broker_ltp(path):
    """A saved broker LTP/quote file -> the last price, best effort across shapes:
    Dhan's marketfeed {"data": {"<segment>": {"<securityId>": {"last_price"|"LTP": X}}}}, a flat
    {"last_price"|"LTP"|"ltp": X}, or Kite's {"EXCH:SYM": {"last_price": X}} (first entry)."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        raise OrbError("could not read %s: %s" % (path, e))
    d = doc.get("data") if isinstance(doc, dict) else None
    if isinstance(d, dict):
        doc = d
    for key in ("last_price", "LTP", "ltp", "lastTradedPrice", "lastPrice"):
        if isinstance(doc, dict) and _num(doc.get(key)) is not None:
            return _num(doc[key])
    if isinstance(doc, dict):
        for v in doc.values():
            if isinstance(v, dict):
                p = broker_ltp_doc(v)
                if p is not None:
                    return p
    return None


def broker_ltp_doc(doc):
    for key in ("last_price", "LTP", "ltp", "lastTradedPrice", "lastPrice"):
        if isinstance(doc, dict) and _num(doc.get(key)) is not None:
            return _num(doc[key])
    if isinstance(doc, dict):
        for v in doc.values():
            if isinstance(v, dict):
                p = broker_ltp_doc(v)
                if p is not None:
                    return p
    return None


def broker_expiry_list(path):
    """A saved Dhan optionchain/expirylist answer (or a bare list of dates) -> sorted ISO date strings."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        raise OrbError("could not read %s: %s" % (path, e))
    if isinstance(doc, dict):
        doc = doc.get("data", doc.get("expiry_dates", doc.get("expiryDates", doc)))
    if not isinstance(doc, list):
        raise OrbError("%s does not look like an expiry-list answer (a list of dates)" % path)
    out = sorted(set(str(x)[:10] for x in doc))
    if not out:
        raise OrbError("%s has no expiry dates" % path)
    return out


def broker_option(path, strike, opt_type):
    """A saved Dhan option-chain answer -> {"security_id", "ltp", "trading_symbol"} for one strike
    and type (CE/PE), or None if that strike is not in the file. Accepts Dhan's v2 shape
    {"data": {"last_price": idx, "oc": {"<strike>": {"ce": {...}, "pe": {...}}}}} and a flatter
    list [{"strike", "option_type", "security_id", "ltp"}, ...]."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        raise OrbError("could not read %s: %s" % (path, e))
    d = doc.get("data") if isinstance(doc, dict) else doc
    side = "ce" if opt_type == "CE" else "pe"
    oc = d.get("oc") if isinstance(d, dict) else None
    if isinstance(oc, dict):
        for k, v in oc.items():
            try:
                if abs(float(k) - float(strike)) < 0.01:
                    leg = (v or {}).get(side) or {}
                    sid = leg.get("security_id") or leg.get("securityId") or leg.get("SEM_SMST_SECURITY_ID")
                    return {"security_id": str(sid) if sid is not None else None,
                            "ltp": _num(leg.get("last_price") or leg.get("ltp") or leg.get("LTP")),
                            "trading_symbol": leg.get("trading_symbol") or leg.get("tradingSymbol")}
            except (TypeError, ValueError):
                continue
        return None
    if isinstance(d, list):
        for row in d:
            if not isinstance(row, dict):
                continue
            rtype = str(row.get("option_type") or row.get("optionType") or "").upper()
            try:
                rstrike = float(row.get("strike") or row.get("strike_price") or row.get("strikePrice"))
            except (TypeError, ValueError):
                continue
            if rtype == opt_type and abs(rstrike - float(strike)) < 0.01:
                sid = row.get("security_id") or row.get("securityId")
                return {"security_id": str(sid) if sid is not None else None,
                        "ltp": _num(row.get("ltp") or row.get("last_price") or row.get("LTP")),
                        "trading_symbol": row.get("trading_symbol") or row.get("tradingSymbol")}
        return None
    return None


# ---------------------------------------------------------------- config

def read_config(path=CONFIG_PATH):
    cfg = dict(DEFAULT_CONFIG)
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except ValueError as e:
            raise OrbError("%s is not valid JSON: %s" % (path, e))
        if not isinstance(doc, dict):
            raise OrbError("%s should hold a settings object" % path)
        for k in DEFAULT_CONFIG:
            if k in doc and doc[k] is not None:
                cfg[k] = doc[k]
    validate_config(cfg)
    return cfg


def validate_config(cfg):
    parse_hhmm(cfg["or_start"], "or_start")
    if not (isinstance(cfg["or_minutes"], (int, float)) and cfg["or_minutes"] > 0
            and float(cfg["or_minutes"]).is_integer()):
        raise OrbError("or_minutes wants a whole number of minutes, not %r" % (cfg["or_minutes"],))
    if not (isinstance(cfg["buffer_pct"], (int, float)) and cfg["buffer_pct"] >= 0):
        raise OrbError("buffer_pct wants a percentage of the range, not %r" % (cfg["buffer_pct"],))
    if cfg["stop_loss_mode"] not in STOP_MODES:
        raise OrbError("stop_loss_mode is one of %s, not %r" % (", ".join(STOP_MODES), cfg["stop_loss_mode"]))
    exit_t = parse_hhmm(cfg["exit_time"], "exit_time")
    cutoff_t = parse_hhmm(cfg["no_new_trade_after"], "no_new_trade_after")
    if cutoff_t > exit_t:
        raise OrbError("no_new_trade_after (%s) must be at or before exit_time (%s)" % (
            cfg["no_new_trade_after"], cfg["exit_time"]))
    if not (isinstance(cfg["lots"], (int, float)) and cfg["lots"] > 0 and float(cfg["lots"]).is_integer()):
        raise OrbError("lots wants a whole number, not %r" % (cfg["lots"],))
    if cfg.get("lot_size") is not None and not (isinstance(cfg["lot_size"], (int, float)) and cfg["lot_size"] > 0):
        raise OrbError("lot_size wants a positive number, not %r" % (cfg["lot_size"],))
    if not (isinstance(cfg["strike_step"], (int, float)) and cfg["strike_step"] > 0):
        raise OrbError("strike_step wants a positive number, not %r" % (cfg["strike_step"],))
    if cfg["expiry_mode"] not in EXPIRY_MODES:
        raise OrbError("expiry_mode is one of %s, not %r" % (", ".join(EXPIRY_MODES), cfg["expiry_mode"]))
    if not (isinstance(cfg["expiry_weekday"], int) and 0 <= cfg["expiry_weekday"] <= 6):
        raise OrbError("expiry_weekday wants 0 (Monday) to 6 (Sunday)")
    if not (isinstance(cfg["cost_points"], (int, float)) and cfg["cost_points"] >= 0):
        raise OrbError("cost_points wants a number of index points, not %r" % (cfg["cost_points"],))
    if not str(cfg.get("underlying") or "").strip():
        raise OrbError("underlying can't be empty")


def write_config(cfg, path=CONFIG_PATH):
    validate_config(cfg)
    write_json(path, cfg)


# ---------------------------------------------------------------- storage

def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def day_path(day, underlying="NIFTY"):
    u = str(underlying).strip().upper()
    name = ("day-%s.json" % day.isoformat()) if u == "NIFTY" else ("day-%s-%s.json" % (u, day.isoformat()))
    return os.path.join(DAY_DIR, name)


def read_day(day, underlying="NIFTY"):
    return read_json(day_path(day, underlying), {"date": day.isoformat(), "underlying": underlying, "fills": {}})


def write_day(day, doc, underlying="NIFTY"):
    write_json(day_path(day, underlying), doc)


def append_trade(trade):
    trades = read_json(TRADES_PATH, [])
    trades.append(trade)
    write_json(TRADES_PATH, trades)


# ---------------------------------------------------------------- the rule: a pure evaluation of the index bars

def evaluate(bars, now_utc, cfg):
    """Pure function: today's opening range, lines, signal, entry and exit-trigger from the
    index's own 1-minute bars, independent of any option fill. Never mutates persisted state."""
    local = to_ist(now_utc)
    day = local.date()
    or_start = parse_hhmm(cfg["or_start"], "or_start")
    or_minutes = int(cfg["or_minutes"])
    exit_t = parse_hhmm(cfg["exit_time"], "exit_time")
    cutoff_t = parse_hhmm(cfg["no_new_trade_after"], "no_new_trade_after")
    open_dt = datetime.datetime.combine(day, or_start)
    or_end = open_dt + datetime.timedelta(minutes=or_minutes)
    close_dt = datetime.datetime.combine(day, CLOSE_T)
    exit_dt = datetime.datetime.combine(day, exit_t)
    cutoff_dt = datetime.datetime.combine(day, cutoff_t)

    res = {"date": day.isoformat(), "or_start": hm(or_start), "or_end": hm(or_end.time()),
           "exit_time": hm(exit_t), "no_new_trade_after": hm(cutoff_t), "now": local.strftime("%H:%M:%S"),
           "status": "waiting", "reason": "", "range": None, "buy_line": None, "sell_line": None,
           "stop_loss_mode": cfg["stop_loss_mode"], "signal": None, "entry": None, "stop_loss_index": None,
           "exit": None, "last_close": None, "calendar_known": day.year in CALENDAR_YEARS, "chart": [], "_bars": []}
    ok, why = trading_day(day)
    if not ok:
        nd = next_trading_day(day)
        res.update(status="market-closed", reason="the NSE is closed today (%s)" % why,
                   next_open=("%s 09:15" % nd.isoformat()) if nd else None)
        return res
    if local < open_dt:
        res.update(status="waiting", reason="the NSE opens at %s; the %d-minute opening range runs to %s" % (
            short(or_start), or_minutes, short(or_end.time())))
        return res

    sorted_bars = sorted((b for b in bars if b["t"] % 60 == 0), key=lambda b: b["t"])
    today_bars = []
    for b in sorted_bars:
        et = to_ist(utc_of(b["t"]))
        if et.date() == day and open_dt <= et < close_dt:
            today_bars.append(dict(b, et=et, end=et + datetime.timedelta(minutes=1)))
    now_ts = ts_of(now_utc)
    closed = [b for b in today_bars if b["t"] + 60 <= now_ts]
    res["_bars"] = closed
    res["chart"] = [{"t": hm(b["et"].time()), "c": r2(b["c"])} for b in closed]
    if closed:
        res["last_close"] = r2(closed[-1]["c"])

    or_bars = [b for b in closed if open_dt <= b["et"] < or_end]
    if local < or_end:
        res.update(status="range-building", reason="%d of %d opening-range bars closed; the range is set at %s" % (
            len(or_bars), or_minutes, short(or_end.time())))
        return res
    if not or_bars:
        res.update(status="no-data", reason="no 1-minute bars for the opening range yet")
        return res

    rhigh, rlow = max(b["h"] for b in or_bars), min(b["l"] for b in or_bars)
    width = rhigh - rlow
    buf = width * (float(cfg["buffer_pct"]) / 100.0)
    buy_line, sell_line = r2(rhigh + buf), r2(rlow - buf)
    res["range"] = {"high": r2(rhigh), "low": r2(rlow), "width": r2(width), "bars": len(or_bars),
                    "complete": len(or_bars) >= or_minutes}
    res["buy_line"], res["sell_line"] = buy_line, sell_line
    if cfg["stop_loss_mode"] == "range_edge":
        sl_for_buy, sl_for_sell = r2(rlow), r2(rhigh)
    else:
        sl_for_buy, sl_for_sell = sell_line, buy_line

    post_bars = [b for b in closed if b["et"] >= or_end]
    signal, entry = None, None
    for i, b in enumerate(post_bars):
        if b["et"] >= cutoff_dt:
            break
        side = "bullish" if b["c"] > buy_line else "bearish" if b["c"] < sell_line else None
        if side:
            signal = {"side": side, "bar_start": hm(b["et"].time()), "bar_close_time": hm(b["end"].time()),
                      "close": r2(b["c"])}
            nxt = post_bars[i + 1] if i + 1 < len(post_bars) else None
            if nxt is not None:
                entry = {"time": hm(nxt["et"].time()), "index_price": r2(nxt["o"]), "bar_start": hm(nxt["et"].time())}
            break
    res["signal"] = signal

    if not signal:
        res["status"] = "range-ready"
        res["reason"] = "watching for a close beyond buy %s / sell %s" % (inr(buy_line), inr(sell_line))
        if local >= cutoff_dt:
            res.update(status="done-no-trade", reason="no close beyond either line by %s: no trade today" % (
                short(cutoff_t)))
        return res

    if entry is None:
        res.update(status="signal-" + ("buy" if signal["side"] == "bullish" else "sell"),
                   reason="the %s bar closed %s %s: entry is the open of the next candle, still forming" % (
                       signal["bar_start"], "above buy line" if signal["side"] == "bullish" else "below sell line",
                       inr(buy_line if signal["side"] == "bullish" else sell_line)))
        return res

    res["entry"] = entry
    res["stop_loss_index"] = sl_for_buy if signal["side"] == "bullish" else sl_for_sell
    status = "buy" if signal["side"] == "bullish" else "sell"

    entry_dt = datetime.datetime.combine(day, parse_hhmm(entry["time"], "entry.time"))
    exit_bars = [b for b in post_bars if b["et"] >= entry_dt]
    sl = res["stop_loss_index"]
    hit = None
    for b in exit_bars:
        touched = (b["l"] <= sl) if signal["side"] == "bullish" else (b["h"] >= sl)
        if touched:
            hit = b
            break
    if hit is not None:
        res["status"] = "stopped-out"
        res["exit"] = {"reason": "stop_loss", "time": hm(hit["end"].time()), "index_price": sl}
        return res
    time_bars = [b for b in exit_bars if b["end"] >= exit_dt]
    if time_bars or local >= exit_dt:
        last = exit_bars[-1] if exit_bars else None
        res["status"] = "exited"
        res["exit"] = {"reason": "exit_time", "time": hm(exit_t),
                       "index_price": r2(last["c"]) if last else entry["index_price"]}
        return res
    res["status"] = status
    res["reason"] = "in a %s trade since %s at %s; stop-loss %s" % (
        "Call (bullish)" if signal["side"] == "bullish" else "Put (bearish)", entry["time"],
        inr(entry["index_price"]), inr(sl))
    return res


def public(res):
    return {k: v for k, v in res.items() if not k.startswith("_")}


# ---------------------------------------------------------------- the option leg: strike, expiry, fills, P&L

def atm_strike(index_price, step):
    step = float(step)
    return int(round(float(index_price) / step) * step)


def resolve_expiry(cfg, day, expiry_file=None):
    """(expiry ISO date, source note). A --broker-expiry file always wins; otherwise a weekday
    fallback (config expiry_weekday) that you should check against your broker before trusting it."""
    mode = cfg["expiry_mode"]
    if expiry_file:
        dates = broker_expiry_list(expiry_file)
        upcoming = [d for d in dates if d >= day.isoformat()]
        if not upcoming:
            raise OrbError("%s has no expiry on or after %s" % (expiry_file, day.isoformat()))
        idx = 0 if mode == "this_week" else 1
        if idx >= len(upcoming):
            raise OrbError("%s has no %s expiry after %s" % (
                expiry_file, "next week's" if idx else "this week's", day.isoformat()))
        return upcoming[idx], "broker expiry list"
    wd = int(cfg["expiry_weekday"])
    delta = (wd - day.weekday()) % 7
    this_week = day + datetime.timedelta(days=delta)
    exp = this_week if mode == "this_week" else this_week + datetime.timedelta(days=7)
    is_index = str(cfg["underlying"]).strip().upper() in INDEX_YAHOO
    if is_index:
        note = ("a guess (weekday %d): confirm the real weekly expiry against your Dhan MCP's "
                 "expiry list before trusting it" % wd)
    else:
        note = ("a WEEKLY-expiry guess (weekday %d), but most individual stocks only have MONTHLY "
                 "F&O expiry (the last Thursday of the month), not weekly - pass --broker-expiry so "
                 "this comes from Dhan's real expiry list instead of guessing wrong" % wd)
    return exp.isoformat(), note


def build_option(ev, cfg, day, chain_file=None, expiry_file=None):
    if not ev.get("entry") or not ev.get("signal"):
        return None
    opt_type = "CE" if ev["signal"]["side"] == "bullish" else "PE"
    strike = atm_strike(ev["entry"]["index_price"], cfg["strike_step"])
    expiry, expiry_source = resolve_expiry(cfg, day, expiry_file)
    opt = {"underlying": cfg["underlying"], "type": opt_type, "strike": strike, "expiry": expiry,
           "expiry_source": expiry_source, "security_id": None, "trading_symbol": None, "ltp": None}
    if chain_file:
        found = broker_option(chain_file, strike, opt_type)
        if found:
            opt.update(found)
    return opt


def build_dhan_order(cfg, option, transaction_type, qty):
    """The order fields for Claude to pass to the connected Dhan MCP's order-placing tool. These
    are DhanHQ v2's documented order fields; your MCP's exact tool name and casing may differ -
    check its schema before calling it."""
    return {
        "dhanClientId": "<your Dhan client ID, from the connector/environment, never typed here>",
        "transactionType": transaction_type,          # BUY (entry) or SELL (exit) - always BUY to open, long only
        "exchangeSegment": "NSE_FNO",
        "productType": cfg["product_type"],
        "orderType": cfg["order_type"],
        "validity": "DAY",
        "securityId": option.get("security_id") or "<from your Dhan option-chain lookup>",
        "tradingSymbol": option.get("trading_symbol") or ("%s %s %s %s" % (
            cfg["underlying"], option["expiry"], option["strike"], option["type"])),
        "quantity": qty,
    }


def order_qty(cfg):
    """Contracts to buy/sell: lots x lot_size once lot_size is known, else bare lots (and a reminder
    to set lot_size, since NSE revises NIFTY's lot size and an order must use the real one)."""
    if cfg.get("lot_size"):
        return int(cfg["lots"]) * int(cfg["lot_size"])
    return int(cfg["lots"])


def already_logged(day, underlying="NIFTY"):
    u = str(underlying).strip().upper()
    return any(t.get("date") == day.isoformat() and str(t.get("underlying", "NIFTY")).upper() == u
               for t in read_json(TRADES_PATH, []))


def pnl(entry_opt_price, exit_opt_price, entry_idx, exit_idx, side, lots, lot_size, cost_points):
    qty = int(lots) * int(lot_size) if lot_size else None
    idx_points = (exit_idx - entry_idx) if side == "bullish" else (entry_idx - exit_idx)
    idx_points_net = r2(idx_points - cost_points)
    opt_points = None
    amount = None
    if entry_opt_price is not None and exit_opt_price is not None:
        opt_points = r2(exit_opt_price - entry_opt_price)
        if qty:
            amount = r2(opt_points * qty)
    return {"index_points_gross": r2(idx_points), "index_points_net_of_cost": idx_points_net,
            "option_points": opt_points, "qty": qty, "amount": amount, "cost_points": cost_points}


# ---------------------------------------------------------------- decide: merge the pure evaluation with fills

def decide(ev, day_doc, cfg, day, chain_file=None, expiry_file=None, ltp_file=None, premium=None):
    """Advances day_doc["fills"] in place where paper mode can fill immediately, and returns a
    (view, ticket) pair: view is what the dashboard shows, ticket is a pending live order to place
    (or None)."""
    fills = day_doc.setdefault("fills", {})
    ticket = None
    view = dict(public(ev))
    view["mode"] = "paper" if cfg["paper"] else "live"
    view["option"] = fills.get("option")

    if ev.get("entry") and not fills.get("option"):
        opt = build_option(ev, cfg, day, chain_file, expiry_file)
        if opt:
            fills["option"] = opt
            view["option"] = opt

    option = fills.get("option")
    if option and not fills.get("entry"):
        price = option.get("ltp")
        if price is None and ltp_file:
            price = broker_ltp(ltp_file)
        if price is None:
            price = premium
        if price is not None:
            fill = {"price": r2(price), "time": ev["entry"]["time"], "qty": order_qty(cfg),
                    "index_price": ev["entry"]["index_price"], "side": ev["signal"]["side"]}
            if cfg["paper"]:
                fill["order_id"] = "PAPER-%s-ENTRY" % day.isoformat()
                fill["status"] = "paper-filled"
                fills["entry"] = fill
            else:
                ticket = {"leg": "entry", "order": build_dhan_order(cfg, option, "BUY", order_qty(cfg))}
        else:
            view["note"] = "entry signal confirmed, but no option price yet: pass --broker-chain, " \
                            "--broker-ltp or --premium to fill it"

    if option and fills.get("entry") and ev.get("exit") and not fills.get("exit"):
        price = None
        if ltp_file:
            price = broker_ltp(ltp_file)
        if price is None and chain_file:
            found = broker_option(chain_file, option["strike"], option["type"])
            price = found["ltp"] if found else None
        if price is None:
            price = premium
        if price is not None:
            fill = {"price": r2(price), "time": ev["exit"]["time"], "reason": ev["exit"]["reason"],
                    "index_price": ev["exit"]["index_price"]}
            qty = fills["entry"].get("qty") or order_qty(cfg)
            if cfg["paper"]:
                fill["order_id"] = "PAPER-%s-EXIT" % day.isoformat()
                fill["status"] = "paper-filled"
                fills["exit"] = fill
            else:
                ticket = {"leg": "exit", "order": build_dhan_order(cfg, option, "SELL", qty)}
        else:
            view["note"] = "exit triggered (%s), but no option price yet: pass --broker-chain, " \
                            "--broker-ltp or --premium to fill it" % ev["exit"]["reason"]

    view["entry_fill"] = fills.get("entry")
    view["exit_fill"] = fills.get("exit")
    if fills.get("entry") and fills.get("exit"):
        # P&L is computed from the fills themselves (each carries the index price and side it was
        # made at), never from the freshly re-evaluated `ev`: once both legs are filled the trade is
        # closed for good, whatever a later `--now` or a shorter bar file would say today.
        ef, xf = fills["entry"], fills["exit"]
        p = pnl(ef["price"], xf["price"], ef["index_price"], xf["index_price"], ef["side"],
                cfg["lots"], cfg.get("lot_size"), cfg["cost_points"])
        view["pnl"] = p
        # One trade a day per underlying (rule 6): dedupe against the log itself, not an in-memory
        # flag, so a `check` run without --write (or re-run after one) never double-counts the
        # same day's trade.
        if not already_logged(day, cfg["underlying"]):
            append_trade({"date": day.isoformat(), "underlying": cfg["underlying"], "side": ef["side"],
                          "option": option, "entry": ef, "exit": xf, "opening_range": ev.get("range"),
                          "pnl": p, "mode": view["mode"]})
    return view, ticket


# ---------------------------------------------------------------- CLI: check

def _bars_from_flags(a, underlying="NIFTY"):
    if a.broker_bars:
        return load_broker_bars(a.broker_bars)
    if a.offline:
        with open(a.offline, encoding="utf-8") as fh:
            doc = json.load(fh)
        c = broker_candles(doc)
        if c is not None:
            return {"source": "offline", "bars": c, "data_time": None}
        return parse_yahoo_chart(json.dumps(doc), underlying)
    return fetch_yahoo_bars(underlying)


def cmd_check(a):
    cfg = read_config()
    if a.symbol:
        cfg = dict(cfg)
        cfg["underlying"] = a.symbol.strip().upper()
    now = parse_now(a.now)
    day = to_ist(now).date()
    chart = _bars_from_flags(a, cfg["underlying"])
    load_holidays(fetch=not a.no_fetch)
    ev = evaluate(chart["bars"], now, cfg)
    day_doc = read_day(day, cfg["underlying"])
    view, ticket = decide(ev, day_doc, cfg, day, a.broker_chain, a.broker_expiry, a.broker_ltp, a.premium)
    view["data_source"] = chart["source"]
    view["pending_order"] = ticket
    day_doc["last_view"] = view
    if a.write:
        write_day(day, day_doc, cfg["underlying"])
    if a.json:
        print(json.dumps(view, indent=2, ensure_ascii=False))
    else:
        print(describe(view))
        if ticket:
            print()
            print("LIVE ORDER READY (%s leg) - pass this to your Dhan MCP's order tool, "
                  "then run `orb.py fill`:" % ticket["leg"])
            print(json.dumps(ticket["order"], indent=2))
    return 0


def describe(v):
    lines = ["india-orb  %s  %s IST  status: %s" % (v["date"], v["now"], v["status"].upper().replace("-", " "))]
    if v.get("range"):
        lines.append("Opening range %s-%s: high %s, low %s (%d bars). Buy line %s, sell line %s." % (
            v["or_start"], v["or_end"], inr(v["range"]["high"]), inr(v["range"]["low"]), v["range"]["bars"],
            inr(v["buy_line"]), inr(v["sell_line"])))
    if v.get("reason"):
        lines.append(v["reason"])
    if v.get("entry"):
        lines.append("Entry %s at index %s. Stop-loss (index) %s." % (
            v["entry"]["time"], inr(v["entry"]["index_price"]), inr(v["stop_loss_index"])))
    if v.get("option"):
        o = v["option"]
        lines.append("Option: %s %s %s expiry %s%s" % (
            o["underlying"], o["strike"], o["type"], o["expiry"],
            " (security id %s)" % o["security_id"] if o.get("security_id") else " (no security id yet)"))
    if v.get("entry_fill"):
        lines.append("Entry filled %s at %s (%s)." % (
            v["entry_fill"]["time"], inr(v["entry_fill"]["price"]), v["entry_fill"]["status"]))
    if v.get("exit"):
        lines.append("Exit (%s) at %s, index %s." % (v["exit"]["reason"], v["exit"]["time"],
                     inr(v["exit"]["index_price"])))
    if v.get("exit_fill"):
        lines.append("Exit filled at %s (%s)." % (inr(v["exit_fill"]["price"]), v["exit_fill"]["status"]))
    if v.get("pnl"):
        p = v["pnl"]
        amt = (" = %s" % inr(p["amount"])) if p["amount"] is not None else ""
        lines.append("P&L: index %+g pts (net of %.1f pt cost: %+g); option %+g pts%s." % (
            p["index_points_gross"], p["cost_points"], p["index_points_net_of_cost"],
            p["option_points"] if p["option_points"] is not None else 0, amt))
    if v.get("note"):
        lines.append("Note: " + v["note"])
    lines.append("Mode: %s." % v["mode"].upper())
    return "\n".join(lines)


def cmd_fill(a):
    underlying = (a.symbol or read_config()["underlying"]).strip().upper()
    now = parse_now(a.now)
    day = to_ist(now).date()
    day_doc = read_day(day, underlying)
    fills = day_doc.setdefault("fills", {})
    if not fills.get("option"):
        print("no option leg is pending for %s yet: run `check` first" % day.isoformat(), file=sys.stderr)
        return 1
    leg = a.leg
    if leg == "entry" and fills.get("entry"):
        print("the entry leg for %s is already filled" % day.isoformat(), file=sys.stderr)
        return 1
    if leg == "exit" and not fills.get("entry"):
        print("there is no filled entry to exit for %s" % day.isoformat(), file=sys.stderr)
        return 1
    if leg == "exit" and fills.get("exit"):
        print("the exit leg for %s is already filled" % day.isoformat(), file=sys.stderr)
        return 1
    last_view = day_doc.get("last_view") or {}
    fill = {"price": r2(a.price), "order_id": a.order_id, "status": a.status, "qty": a.qty,
            "time": to_ist(now).strftime("%H:%M")}
    if leg == "entry":
        if not last_view.get("entry") or not last_view.get("signal"):
            print("run `check --write` first so there is a pending entry to confirm", file=sys.stderr)
            return 1
        fill["index_price"] = last_view["entry"]["index_price"]
        fill["side"] = last_view["signal"]["side"]
    else:
        if not last_view.get("exit"):
            print("run `check --write` first so there is a pending exit to confirm", file=sys.stderr)
            return 1
        fill["index_price"] = last_view["exit"]["index_price"]
        fill["reason"] = last_view["exit"]["reason"]
    fills[leg] = fill
    write_day(day, day_doc, underlying)
    print("recorded the %s fill for %s: %s at %s. Run `check --write` again to refresh the dashboard."
          % (leg, day.isoformat(), a.status, inr(a.price)))
    return 0


# ---------------------------------------------------------------- CLI: config / mode / trades

def cmd_config_show(a):
    print(json.dumps(read_config(), indent=2))
    return 0


def cmd_config_set(a):
    cfg = read_config()
    if a.underlying is not None:
        cfg["underlying"] = a.underlying.strip().upper()
    if a.or_minutes is not None:
        cfg["or_minutes"] = a.or_minutes
    if a.or_start is not None:
        cfg["or_start"] = a.or_start
    if a.buffer is not None:
        cfg["buffer_pct"] = a.buffer
    if a.stop_loss_mode is not None:
        cfg["stop_loss_mode"] = a.stop_loss_mode
    if a.exit_time is not None:
        cfg["exit_time"] = a.exit_time
    if a.no_new_trade_after is not None:
        cfg["no_new_trade_after"] = a.no_new_trade_after
    if a.lots is not None:
        cfg["lots"] = a.lots
    if a.lot_size is not None:
        cfg["lot_size"] = a.lot_size
    if a.strike_step is not None:
        cfg["strike_step"] = a.strike_step
    if a.expiry is not None:
        cfg["expiry_mode"] = a.expiry
    if a.cost_points is not None:
        cfg["cost_points"] = a.cost_points
    write_config(cfg)
    print(json.dumps(cfg, indent=2))
    return 0


def cmd_mode_show(a):
    print(json.dumps({"mode": "paper" if read_config()["paper"] else "live"}))
    return 0


def cmd_mode_set(a):
    cfg = read_config()
    if a.which == "paper":
        cfg["paper"] = True
        write_config(cfg)
        print("switched to PAPER. No real orders will be sent.")
        return 0
    if not a.confirm:
        print("switching to LIVE needs --confirm \"a phrase of your choosing\": this is the one yes that "
              "turns paper into real money. Nothing changed.", file=sys.stderr)
        return 1
    cfg["paper"] = False
    write_config(cfg)
    print("switched to LIVE, confirmed with: %r. Real orders will be proposed from the next signal; "
          "each one still needs your Dhan MCP order tool's own Allow once / Deny card." % a.confirm)
    return 0


def cmd_trades(a):
    trades = read_json(TRADES_PATH, [])
    if a.symbol:
        sym = a.symbol.strip().upper()
        trades = [t for t in trades if str(t.get("underlying", "NIFTY")).upper() == sym]
    if not a.all:
        today = to_ist(parse_now(a.now)).date().isoformat()
        trades = [t for t in trades if t["date"] == today]
    if a.json:
        print(json.dumps(trades, indent=2, ensure_ascii=False))
        return 0
    if not trades:
        print("no trades" + ("" if a.all else " today"))
        return 0
    total = 0.0
    for t in trades:
        amt = (t.get("pnl") or {}).get("amount")
        total += amt or 0.0
        print("%s  %s %s %s %s  entry %s exit %s  P&L %s" % (
            t["date"], t.get("underlying", "NIFTY"), t["option"]["type"], t["option"]["strike"], t["side"],
            inr(t["entry"]["price"]), inr(t["exit"]["price"]), inr(amt) if amt is not None else "n/a"))
    print("Total: %s" % inr(total))
    return 0


# ---------------------------------------------------------------- dashboard

DASHBOARD_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>india-orb dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
%(refresh)s
<style>
  :root { color-scheme: light dark; }
  body { font-family: -apple-system, Segoe UI, Roboto, sans-serif; margin: 0; padding: 24px;
         background: #0b0d12; color: #e7e9ee; }
  .wrap { max-width: 960px; margin: 0 auto; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .sub { color: #93a0b4; font-size: 13px; margin-bottom: 20px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  .card { background: #161a23; border: 1px solid #262c3a; border-radius: 10px; padding: 16px; }
  .status { display: inline-block; padding: 4px 12px; border-radius: 999px; font-weight: 600; font-size: 13px; }
  .status.waiting, .status.range-building { background: #2a3140; color: #93a0b4; }
  .status.range-ready { background: #2a3f2a; color: #8fe28f; }
  .status.buy, .status.signal-buy { background: #163f2e; color: #4ade80; }
  .status.sell, .status.signal-sell { background: #3f1f1f; color: #f87171; }
  .status.stopped-out { background: #4a1f1f; color: #fca5a5; }
  .status.exited, .status.done-no-trade { background: #26324a; color: #93c5fd; }
  .mode-paper { color: #4ade80; } .mode-live { color: #f87171; font-weight: 700; }
  table { width: 100%%; border-collapse: collapse; font-size: 13px; }
  td, th { padding: 6px 4px; border-bottom: 1px solid #262c3a; text-align: left; }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  button { background: #262c3a; color: #e7e9ee; border: 1px solid #38405a; border-radius: 6px;
           padding: 8px 14px; cursor: pointer; font-size: 13px; }
  button.danger { background: #4a1f1f; border-color: #6b2e2e; }
  button.primary { background: #163f2e; border-color: #1f6b4a; }
  label { font-size: 12px; color: #93a0b4; display: block; margin: 8px 0 3px; }
  input, select { width: 100%%; box-sizing: border-box; background: #0b0d12; border: 1px solid #38405a;
                  border-radius: 6px; color: #e7e9ee; padding: 6px 8px; font-size: 13px; }
  svg { background: #0b0d12; border-radius: 8px; width: 100%%; height: 220px; }
  .confirm-box { margin-top: 10px; padding: 10px; background: #2a1f1f; border: 1px solid #6b2e2e;
                 border-radius: 8px; font-size: 13px; }
  .foot { margin-top: 24px; color: #5a6578; font-size: 12px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>india-orb &mdash; Opening Range Breakout</h1>
  <div class="sub" id="sub">loading&hellip;</div>
  <div class="grid">
    <div class="card">
      <div><span id="status" class="status waiting">WAITING</span>
           &nbsp; mode: <span id="mode" class="mode-paper">PAPER</span></div>
      <p id="reason" style="color:#93a0b4; font-size:13px;"></p>
      <table id="facts"></table>
    </div>
    <div class="card">
      <strong>Option</strong>
      <table id="option"></table>
    </div>
  </div>
  <div class="card" style="margin-top:16px;">
    <strong id="chartTitle">today</strong>
    <svg id="chart" viewBox="0 0 800 220" preserveAspectRatio="none"></svg>
  </div>
  <div class="grid" style="margin-top:16px;">
    <div class="card">
      <strong>Today's trades</strong>
      <table id="trades"></table>
      <p id="total" style="margin-top:8px; font-weight:600;"></p>
    </div>
    <div class="card">
      <strong>Settings</strong>
      <div id="settings"></div>
      <button class="primary" id="save" style="margin-top:10px;">Save settings</button>
      <hr style="border-color:#262c3a; margin:16px 0;">
      <strong>Trading mode</strong>
      <p style="font-size:12px; color:#93a0b4;">Paper trade simulates fills and sends nothing to Dhan.
         Live sends real orders through your connected Dhan MCP.</p>
      <button id="goPaper">Switch to paper</button>
      <button class="danger" id="goLive">Switch to live</button>
      <div id="confirmBox" style="display:none;" class="confirm-box"></div>
    </div>
  </div>
  <div class="foot">%(static_note)s</div>
</div>
<script>
const EMBEDDED = %(data_json)s;
const LIVE_API = %(live_api)s;
function fmtInr(x){ if(x===null||x===undefined) return "\u2013";
  const n = Number(x); const sign = n<0 ? "-":""; const v = Math.abs(n).toFixed(2);
  return sign + "\u20b9" + v; }
function row(cells){ return "<tr>" + cells.map(c=>"<td class='"+(c.num?'num':'')+"'>"+c.v+"</td>").join("") + "</tr>"; }
function render(d){
  const v = d.view || {}, cfg = d.config || {}, trades = d.trades || [];
  document.getElementById("sub").textContent = (v.date||"") + "  " + (v.now||"") + " IST";
  const st = document.getElementById("status");
  st.textContent = (v.status||"waiting").toUpperCase().replace(/-/g," ");
  st.className = "status " + (v.status||"waiting");
  const modeEl = document.getElementById("mode");
  modeEl.textContent = (v.mode||"paper").toUpperCase();
  modeEl.className = v.mode === "live" ? "mode-live" : "mode-paper";
  document.getElementById("reason").textContent = v.reason || v.note || "";
  document.getElementById("chartTitle").textContent = (cfg.underlying || "NIFTY") + " \u2014 today";
  const facts = [];
  if (v.range) facts.push(row([{v:"Opening range"},{v:v.or_start+"-"+v.or_end}]));
  if (v.range) facts.push(row([{v:"Range high / low"},{v:fmtInr(v.range.high)+" / "+fmtInr(v.range.low)}]));
  if (v.buy_line) facts.push(row([{v:"Buy line"},{v:fmtInr(v.buy_line)}]));
  if (v.sell_line) facts.push(row([{v:"Sell line"},{v:fmtInr(v.sell_line)}]));
  if (v.entry) facts.push(row([{v:"Entry"},{v:v.entry.time+" @ "+fmtInr(v.entry.index_price)}]));
  if (v.stop_loss_index) facts.push(row([{v:"Stop-loss (index)"},{v:fmtInr(v.stop_loss_index)}]));
  if (v.exit) facts.push(row([{v:"Exit"},{v:v.exit.time+" ("+v.exit.reason+")"}]));
  document.getElementById("facts").innerHTML = facts.join("");
  const opt = [];
  if (v.option){
    const o = v.option;
    opt.push(row([{v:"Contract"},{v:o.underlying+" "+o.strike+" "+o.type}]));
    opt.push(row([{v:"Expiry"},{v:o.expiry}]));
    opt.push(row([{v:"Lots"},{v:cfg.lots}]));
    opt.push(row([{v:"Live price"},{v:fmtInr(o.ltp)}]));
    if (v.entry_fill) opt.push(row([{v:"Entry fill"},{v:fmtInr(v.entry_fill.price)+" ("+v.entry_fill.status+")"}]));
    if (v.exit_fill) opt.push(row([{v:"Exit fill"},{v:fmtInr(v.exit_fill.price)+" ("+v.exit_fill.status+")"}]));
    if (v.pnl) opt.push(row([{v:"P&L"},{v:fmtInr(v.pnl.amount)+"  ("+v.pnl.index_points_net_of_cost+" idx pts net)"}]));
  } else {
    opt.push(row([{v:"No option bought yet"},{v:""}]));
  }
  document.getElementById("option").innerHTML = opt.join("");
  const tr = trades.map(t => row([{v:t.date},{v:t.option.type+" "+t.option.strike},{v:t.side},
    {v:fmtInr(t.entry.price), num:true},{v:fmtInr(t.exit.price), num:true},
    {v:fmtInr((t.pnl||{}).amount), num:true}]));
  document.getElementById("trades").innerHTML = tr.join("") || row([{v:"no trades yet"},{v:""}]);
  let total = 0; trades.forEach(t => total += ((t.pnl||{}).amount||0));
  document.getElementById("total").textContent = "Total: " + fmtInr(total);
  drawChart(v);
  renderSettings(cfg);
}
function drawChart(v){
  const svg = document.getElementById("chart");
  const bars = v.chart || [];
  if (!bars.length){ svg.innerHTML = ""; return; }
  const W=800,H=220,pad=10;
  const closes = bars.map(b=>b.c);
  let lo = Math.min(...closes), hi = Math.max(...closes);
  if (v.range){ lo = Math.min(lo, v.sell_line||lo); hi = Math.max(hi, v.buy_line||hi); }
  if (hi===lo){ hi+=1; lo-=1; }
  const y = p => H - pad - (p-lo)/(hi-lo)*(H-2*pad);
  const x = i => pad + i/(bars.length-1||1)*(W-2*pad);
  let svgParts = [];
  function hline(val,color,dash){ if(val===null||val===undefined) return;
    svgParts.push('<line x1="0" y1="'+y(val)+'" x2="'+W+'" y2="'+y(val)+'" stroke="'+color+'" stroke-width="1" '
      + (dash?'stroke-dasharray="4 3"':'') + '/>'); }
  if (v.range){
    const y1=y(v.range.high), y2=y(v.range.low);
    svgParts.push('<rect x="0" y="'+Math.min(y1,y2)+'" width="'+W+'" height="'+Math.abs(y2-y1)+'" fill="#38405a" opacity="0.25"/>');
  }
  hline(v.buy_line, "#4ade80", true);
  hline(v.sell_line, "#f87171", true);
  hline(v.stop_loss_index, "#fbbf24", true);
  const path = bars.map((b,i) => (i===0?"M":"L") + x(i).toFixed(1) + "," + y(b.c).toFixed(1)).join(" ");
  svgParts.push('<path d="'+path+'" fill="none" stroke="#7aa2f7" stroke-width="1.5"/>');
  if (v.entry){
    const ei = bars.findIndex(b => b.t === v.entry.time);
    if (ei >= 0) svgParts.push('<circle cx="'+x(ei)+'" cy="'+y(v.entry.index_price)+'" r="4" fill="#4ade80"/>');
  }
  svg.innerHTML = svgParts.join("");
}
const FIELDS = [
  ["or_minutes","Opening range time (minutes)","number"],
  ["buffer_pct","Buffer (%%)","number"],
  ["stop_loss_mode","Stop-loss",["range_edge","opposite_line"]],
  ["exit_time","Exit time (HH:MM)","text"],
  ["no_new_trade_after","No new trade after (HH:MM)","text"],
  ["lots","Number of lots","number"],
  ["lot_size","Lot size","number"],
  ["expiry_mode","Expiry",["this_week","next_week"]],
  ["cost_points","Cost per trade (index points)","number"],
];
function renderSettings(cfg){
  const box = document.getElementById("settings");
  if (box.dataset.built) { FIELDS.forEach(([k])=>{ const el=document.getElementById("f_"+k);
    if (el && document.activeElement !== el) el.value = cfg[k] ?? ""; }); return; }
  box.dataset.built = "1";
  box.innerHTML = FIELDS.map(([k,label,type]) => {
    if (Array.isArray(type)){
      const opts = type.map(o=>'<option value="'+o+'"'+(cfg[k]===o?" selected":"")+'>'+o+'</option>').join("");
      return '<label>'+label+'</label><select id="f_'+k+'">'+opts+'</select>';
    }
    return '<label>'+label+'</label><input id="f_'+k+'" type="'+type+'" value="'+(cfg[k] ?? "")+'">';
  }).join("");
}
function saveSettings(){
  const patch = {};
  FIELDS.forEach(([k,label,type]) => {
    const el = document.getElementById("f_"+k);
    if (!el) return;
    patch[k] = (type === "number") ? Number(el.value) : el.value;
  });
  api("POST", "/api/config", patch).then(load).catch(e => alert(e));
}
let liveData = EMBEDDED;
function api(method, path, body){
  if (!LIVE_API) return Promise.reject("this is a static export: run `orb.py serve` for a live dashboard");
  return fetch(path, {method, headers: {"Content-Type":"application/json"},
    body: body ? JSON.stringify(body) : undefined})
    .then(r => r.json().then(j => { if(!r.ok) throw (j.error||r.statusText); return j; }));
}
function load(){
  if (!LIVE_API){ render(liveData); return; }
  api("GET","/api/state").then(d => { liveData = d; render(d); });
}
document.getElementById("save").addEventListener("click", saveSettings);
document.getElementById("goPaper").addEventListener("click", () => {
  api("POST","/api/mode", {mode:"paper"}).then(load).catch(e=>alert(e));
});
document.getElementById("goLive").addEventListener("click", () => {
  api("POST","/api/mode", {mode:"live"}).then(resp => {
    const box = document.getElementById("confirmBox");
    box.style.display = "block";
    box.innerHTML = "Switching to LIVE sends real orders through Dhan. Click again to confirm within "
      + Math.round(resp.ttl/60) + " minute(s)."
      + '<br><button class="danger" id="confirmLive" style="margin-top:8px;">Yes, go live</button>';
    document.getElementById("confirmLive").addEventListener("click", () => {
      api("POST","/api/mode", {mode:"live", confirm:true, token: resp.token}).then(() => {
        box.style.display = "none"; load();
      }).catch(e => alert(e));
    });
  }).catch(e => alert(e));
});
render(EMBEDDED);
if (LIVE_API) setInterval(load, 5000);
</script>
</body>
</html>
"""


def dashboard_payload(day, cfg):
    # serve/dashboard never fetch data or talk to a broker themselves: they only show what the last
    # `check --write` already saved to trader-in/orb/day-<date>.json (or day-<SYMBOL>-<date>.json).
    day_doc = read_day(day, cfg["underlying"])
    view = day_doc.get("last_view") or {"date": day.isoformat(), "status": "waiting", "mode":
                                        "paper" if cfg["paper"] else "live", "chart": []}
    sym = str(cfg["underlying"]).strip().upper()
    trades = [t for t in read_json(TRADES_PATH, [])
              if t["date"] == day.isoformat() and str(t.get("underlying", "NIFTY")).upper() == sym]
    return {"view": view, "config": cfg, "trades": trades}


def render_dashboard_html(payload, live_api):
    return DASHBOARD_TEMPLATE % {
        "data_json": json.dumps(payload, ensure_ascii=False),
        "live_api": "true" if live_api else "false",
        "refresh": "" if live_api else '<meta http-equiv="refresh" content="30">',
        "static_note": ("Live: served by `orb.py serve`." if live_api else
                        "Static export (`orb.py dashboard --write`): reopen or refresh after the "
                        "next `check`, or run `orb.py serve` for a live page."),
    }


def cmd_dashboard(a):
    cfg = read_config()
    if a.symbol:
        cfg = dict(cfg)
        cfg["underlying"] = a.symbol.strip().upper()
    day = to_ist(parse_now(a.now)).date()
    payload = dashboard_payload(day, cfg)
    html = render_dashboard_html(payload, live_api=False)
    out = a.out or os.path.join(DAY_DIR, "dashboard.html")
    if a.write:
        d = os.path.dirname(out)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(html)
        print("wrote %s" % out)
    else:
        print(html)
    return 0


# ---------------------------------------------------------------- serve (local control plane only: no network)

class OrbHandler(http.server.BaseHTTPRequestHandler):
    server_version = "india-orb/1.0"
    symbol = None  # set by cmd_serve's --symbol; overrides config's underlying for this server only

    def log_message(self, fmt, *args):
        pass

    def _cfg(self):
        cfg = read_config()
        if self.symbol:
            cfg = dict(cfg)
            cfg["underlying"] = self.symbol
        return cfg

    def _json(self, code, doc):
        body = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            cfg = self._cfg()
            day = to_ist(utc_now()).date()
            html = render_dashboard_html(dashboard_payload(day, cfg), live_api=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
        elif self.path == "/api/state":
            cfg = self._cfg()
            day = to_ist(utc_now()).date()
            self._json(200, dashboard_payload(day, cfg))
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json(400, {"error": "bad JSON"})
        if self.path == "/api/config":
            try:
                cfg = read_config()
                for k, v in body.items():
                    if k in DEFAULT_CONFIG:
                        cfg[k] = v
                write_config(cfg)
            except OrbError as e:
                return self._json(400, {"error": str(e)})
            return self._json(200, cfg)
        if self.path == "/api/mode":
            return self._handle_mode(body)
        return self._json(404, {"error": "not found"})

    def _handle_mode(self, body):
        cfg = read_config()
        mode = body.get("mode")
        if mode == "paper":
            cfg["paper"] = True
            write_config(cfg)
            try:
                os.remove(MODE_PENDING_PATH)
            except OSError:
                pass
            return self._json(200, {"mode": "paper"})
        if mode != "live":
            return self._json(400, {"error": "mode is \"paper\" or \"live\""})
        if body.get("confirm"):
            pending = read_json(MODE_PENDING_PATH)
            if not pending or pending.get("token") != body.get("token") or time.time() > pending.get("expires", 0):
                return self._json(400, {"error": "that confirmation has expired: click \"Switch to live\" again"})
            cfg["paper"] = False
            write_config(cfg)
            try:
                os.remove(MODE_PENDING_PATH)
            except OSError:
                pass
            return self._json(200, {"mode": "live"})
        token = secrets.token_hex(8)
        write_json(MODE_PENDING_PATH, {"token": token, "expires": time.time() + MODE_CONFIRM_TTL})
        return self._json(200, {"status": "confirm_required", "token": token, "ttl": MODE_CONFIRM_TTL})


def cmd_serve(a):
    OrbHandler.symbol = a.symbol.strip().upper() if a.symbol else None
    with socketserver.TCPServer((a.bind, a.port), OrbHandler) as httpd:
        print("india-orb dashboard: http://%s:%d/  (Ctrl+C to stop)" % (a.bind or "127.0.0.1", a.port))
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


# ---------------------------------------------------------------- main

def main(argv=None):
    p = argparse.ArgumentParser(prog="orb.py", description="ORB algo + dashboard (india-orb)")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="advance today's algo one step")
    c.add_argument("--symbol", help="an NSE symbol to trade instead of the config default, e.g. FIVESTAR "
                   "(index names like NIFTY/BANKNIFTY also work)")
    c.add_argument("--broker-bars", action="append", help="a saved Dhan 1-minute candle file (repeatable)")
    c.add_argument("--broker-chain", help="a saved Dhan option-chain file (for the ATM strike's price/security id)")
    c.add_argument("--broker-expiry", help="a saved Dhan expiry-list file")
    c.add_argument("--broker-ltp", help="a saved Dhan LTP/quote file for the option bought")
    c.add_argument("--premium", type=float, help="manual option price, when no broker file has one yet")
    c.add_argument("--offline", help="a saved chart file instead of a live Yahoo fetch (testing)")
    c.add_argument("--now", help="IST time to evaluate as of, e.g. \"2026-10-19 09:50\" (testing/replay)")
    c.add_argument("--no-fetch", action="store_true", help="do not fetch the NSE holiday list")
    c.add_argument("--write", action="store_true", help="save trader-in/orb/day-<date>.json")
    c.add_argument("--json", action="store_true", help="print the full state as JSON")
    c.set_defaults(func=cmd_check)

    f = sub.add_parser("fill", help="record a broker fill for the pending leg")
    f.add_argument("--symbol", help="the symbol this fill is for (default: the config underlying)")
    f.add_argument("--leg", choices=("entry", "exit"), required=True)
    f.add_argument("--price", type=float, required=True)
    f.add_argument("--order-id")
    f.add_argument("--qty", type=int)
    f.add_argument("--status", default="placed")
    f.add_argument("--now")
    f.set_defaults(func=cmd_fill)

    cfgp = sub.add_parser("config", help="the settings panel")
    cfgsub = cfgp.add_subparsers(dest="cfgcmd", required=True)
    s = cfgsub.add_parser("show")
    s.set_defaults(func=cmd_config_show)
    st = cfgsub.add_parser("set")
    st.add_argument("--underlying", help="the default symbol to trade, e.g. NIFTY or FIVESTAR")
    st.add_argument("--or-minutes", type=int, dest="or_minutes")
    st.add_argument("--or-start", dest="or_start")
    st.add_argument("--buffer", type=float, dest="buffer")
    st.add_argument("--stop-loss-mode", choices=STOP_MODES, dest="stop_loss_mode")
    st.add_argument("--exit-time", dest="exit_time")
    st.add_argument("--no-new-trade-after", dest="no_new_trade_after")
    st.add_argument("--lots", type=int)
    st.add_argument("--lot-size", type=int, dest="lot_size")
    st.add_argument("--strike-step", type=float, dest="strike_step",
                     help="the strike spacing for ATM rounding (NIFTY's 50 is wrong for most stocks)")
    st.add_argument("--expiry", choices=EXPIRY_MODES)
    st.add_argument("--cost-points", type=float, dest="cost_points")
    st.set_defaults(func=cmd_config_set)

    m = sub.add_parser("mode", help="paper or live")
    msub = m.add_subparsers(dest="modecmd", required=True)
    msub.add_parser("show").set_defaults(func=cmd_mode_show)
    mset = msub.add_parser("set")
    mset.add_argument("which", choices=("paper", "live"))
    mset.add_argument("--confirm", help="required to switch to live: any phrase, your explicit yes")
    mset.set_defaults(func=cmd_mode_set)

    t = sub.add_parser("trades", help="today's trades and total (or --all)")
    t.add_argument("--symbol", help="only this symbol's trades (default: every symbol)")
    t.add_argument("--all", action="store_true")
    t.add_argument("--json", action="store_true")
    t.add_argument("--now")
    t.set_defaults(func=cmd_trades)

    d = sub.add_parser("dashboard", help="write the dashboard HTML (static; open it in a browser)")
    d.add_argument("--symbol", help="the symbol to show instead of the config default")
    d.add_argument("--out")
    d.add_argument("--write", action="store_true")
    d.add_argument("--now")
    d.set_defaults(func=cmd_dashboard)

    sv = sub.add_parser("serve", help="a local live dashboard with settings and the paper/live switch")
    sv.add_argument("--symbol", help="the symbol this server shows instead of the config default")
    sv.add_argument("--port", type=int, default=8787)
    sv.add_argument("--bind", default="127.0.0.1")
    sv.set_defaults(func=cmd_serve)

    a = p.parse_args(argv)
    try:
        return a.func(a) or 0
    except OrbError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
