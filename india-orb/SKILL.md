---
name: india-orb
description: >-
  Opening Range Breakout algo and dashboard, built on the user's own rules
  and run through a connected Dhan MCP server (the broker this was built
  for), the same way india-entry and india-broker use a broker MCP: this
  tool never calls Dhan's API itself, it reads whatever Claude saved from
  the connected MCP's read-only tools and, for orders, prints the exact
  fields for Claude to pass to the MCP's order tool, recording the result
  only once Claude reports it back. Watches the NIFTY 50 index on 1-minute
  candles, builds the opening range, and on a close beyond a buffered
  breakout line buys the at-the-money weekly Call or Put, with a fixed
  stop-loss and a hard exit time. One trade a day. Paper trade by default; a
  dashboard (settings panel, live chart, today's trades) and a paper/live
  switch that asks for confirmation before it goes live. Defaults to the
  NIFTY 50 index; pass `--symbol FIVESTAR` (or any NSE trading symbol) to
  run the same rules on a stock instead. Use when the user says "build me
  an ORB algo", "opening range breakout with Dhan", "run my own ORB
  rules", "paper trade my ORB strategy", "show me the ORB dashboard",
  "try it on a stock like FIVESTAR", or "switch my algo to live".
argument-hint: "check | fill | config | mode | trades | dashboard | serve"
---

# india-orb

Your own Opening Range Breakout rules, run mechanically, with a dashboard to
watch it and a paper/live switch you control. It never talks to Dhan: like
`/india-entry` and `/india-broker`, it reads whatever Claude saved from a
**connected Dhan MCP server** and, for orders, prints the exact fields for
Claude to pass to that MCP's order tool - Claude places the order, Claude's
own connector permission card ("Needs approval") is the last check, and
this tool only records what actually happened once Claude reports it back.
Day trading loses most people money; this is mechanical execution of rules
you set, not a prediction, and SEBI's own study found most individual
intraday traders in India lose money.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/orb.py" check --write                                   # advance one step
python3 "${CLAUDE_SKILL_DIR}/orb.py" check --symbol FIVESTAR --write                 # try it on a stock
python3 "${CLAUDE_SKILL_DIR}/orb.py" check --broker-bars nifty-1m.json --write       # with Dhan candles
python3 "${CLAUDE_SKILL_DIR}/orb.py" check --broker-chain chain.json --broker-expiry expiry.json --write
python3 "${CLAUDE_SKILL_DIR}/orb.py" fill --leg entry --price 142.35 --order-id 1234567890
python3 "${CLAUDE_SKILL_DIR}/orb.py" config show
python3 "${CLAUDE_SKILL_DIR}/orb.py" config set --buffer 40 --exit-time 15:15 --lots 2 --expiry next_week
python3 "${CLAUDE_SKILL_DIR}/orb.py" mode show
python3 "${CLAUDE_SKILL_DIR}/orb.py" mode set live --confirm "yes, go live"
python3 "${CLAUDE_SKILL_DIR}/orb.py" trades
python3 "${CLAUDE_SKILL_DIR}/orb.py" dashboard --write      # trader-in/orb/dashboard.html, reopen/refresh
python3 "${CLAUDE_SKILL_DIR}/orb.py" serve --port 8787      # a live local dashboard: settings + mode switch
```

## Your 8 rules

1. **1-minute candles.**
2. **Opening range** = the high and low from 09:15 for `or_minutes` (default
   30: 09:15-09:45).
3. **Buy line** = range high + `buffer_pct`% of the range. **Sell line** =
   range low - `buffer_pct`% of the range (default buffer 40%).
4. A trade is taken only when a candle **closes** beyond a line. You enter
   at the **open of the next candle**.
5. **Stop-loss = the other side of the range. It does not move. No
   target.** This tool reads "the range" literally: the stop sits at the
   *opening range's own high or low* (`stop_loss_mode: "range_edge"`,
   default) - the range low for a buy, the range high for a sell - not the
   buffer line on the far side. If you meant the opposite *trigger line*
   instead, set `stop_loss_mode` to `"opposite_line"` in the settings panel.
   Check which one matches what you had in mind before you go live.
6. **One trade a day.** No new trade after `no_new_trade_after` (default
   15:00).
7. **Exit** when the stop-loss hits, or at `exit_time` (default 15:15),
   whichever is first.
8. **1.5 index points of cost** (`cost_points`) are charged against every
   trade's index-point P&L.

**How the signal becomes a trade.** The signal is the NIFTY 50 **index**
(not a stock). A bullish breakout (close above the buy line) buys the
at-the-money (ATM) **Call**; a bearish breakdown (close below the sell
line) buys the ATM **Put** - long options only, this tool never writes or
shorts anything. The strike is the index price at entry, rounded to the
nearest `strike_step` (default 50). The expiry is this week's weekly expiry
by default (`expiry_mode: "next_week"` picks next week's instead). The
option is exited (sold to close) the moment the **index** hits the
stop-loss level, or at the exit time - whichever first, same as the index
rule.

## Paper first, and a real switch to live

`"paper": true` is the default and the first thing this tool does is
nothing live. In paper mode, `check` fills both legs itself the moment a
real price is available (from `--broker-chain`, `--broker-ltp` or
`--premium`) - a realistic simulated fill, built from Dhan's own quotes
where you give them, but **nothing is ever sent to Dhan**.

Switching to live needs your explicit yes:

- On the command line: `mode set live --confirm "a phrase of your
  choosing"`. No confirm, no switch - you see this if you try it bare.
- On the dashboard: click "Switch to live" once (this starts a 5-minute
  confirmation window and shows a plain warning), then click "Yes, go live"
  to actually confirm it. Clicking "Switch to live" alone changes nothing.
- Switching **back to paper** never needs confirming - the safe direction
  is always one click or one command away.

Once live, `check` **never places an order itself.** It prints the exact
order for Claude to pass to your Dhan MCP's order tool, and waits for `fill`
to record what actually happened (placed, rejected, the real fill price).
**Keep your Dhan MCP's order-placing tool set to "Needs approval", never
"Always allow"** - Claude's own Allow once / Deny card is the last check
before any money moves, on every single order, paper or no.

## Files

| file | what |
| --- | --- |
| `trader-in/orb/config.json` | the settings panel (below) |
| `trader-in/orb/day-<date>.json` | today's full state: range, lines, signal, entry, stop, exit, the option, and any fill recorded for it |
| `trader-in/orb/trades.json` | append-only log of every completed trade, every day, for the dashboard's trade list and `trades` |
| `trader-in/orb/dashboard.html` | written by `dashboard --write`: a static export, refreshes itself every 30s but only shows what was last saved |
| `trader-in/holidays.json` | the NSE holiday cache (same cache the other skills in this pack use) |
| `trader-in/orb/.mode_pending.json` | `serve`'s own short-lived "go live" confirmation token; never hand-edit it |

## With a connected Dhan MCP server

There is no single official Dhan MCP server; several exist with different
tool names (search for "Dhan MCP" or "DhanHQ MCP"), all needing your Dhan
`DHAN_ACCESS_TOKEN` and `DHAN_CLIENT_ID` as the server's own environment
variables or connector settings - **never typed into the chat**. Whichever
one is connected, the pattern is the same one `/india-entry` and
`/india-broker` use for Kite, just for Dhan:

1. **Check the login** with a cheap read (an LTP or fund-limit call). If it
   needs login, follow its own instructions; never ask for a password, PIN
   or TOTP.
2. **1-minute NIFTY candles**: call its intraday-candle tool for the NIFTY
   50 index (Dhan's `IDX_I` segment, security id 13) from today 09:15 to
   now. Save the output verbatim to a file and pass it with `--broker-bars
   FILE` (repeat the flag to merge an earlier and a later chunk). Without
   one, `check` falls back to free Yahoo 1-minute bars for the index only
   (`^NSEI`): free, unofficial, can lag, and **no good for the option leg**,
   since Yahoo has no option prices.
3. **The option chain**, once there is a signal: call its option-chain tool
   for NIFTY at the resolved expiry. Save it and pass `--broker-chain FILE`
   - this is how `check` finds the ATM strike's `security_id` (needed to
   place a real order) and its live price (needed for a realistic paper
   fill or to show "live price" on the dashboard). `--broker-expiry FILE`
   (its expiry-list tool, saved) picks the real this-week/next-week expiry;
   without one, `check` guesses from a weekday (config `expiry_weekday`,
   fallback only) and says so - confirm it before you trust it.
4. **A live quote** for the option already bought: its LTP/quote tool,
   saved, `--broker-ltp FILE`.
5. **Orders**, live mode only: `check` prints the order fields (DhanHQ v2's
   documented shape - your MCP's exact tool name and field casing may
   differ, check its schema) once a signal or exit is confirmed and no fill
   is recorded yet. Claude calls the MCP's order tool with those fields,
   sees its own Allow once / Deny card (because the tool is set to "Needs
   approval"), and then runs `orb.py fill --leg entry|exit --price ...
   --order-id ...` with what the MCP actually returned.

On a `/loop` during market hours: fetch and save a fresh `--broker-bars`
file (and, once in a trade, a fresh `--broker-ltp` or `--broker-chain`),
then run `check --write`. A candle that closed after the file was saved
does not count until a fresher file shows it - same as `/india-entry`.

## The dashboard

`serve` runs a small local web server (standard library only, binds to
`127.0.0.1` - run it only on your own machine) that shows:

- **The status**: waiting, range building, range ready, buy, sell, stopped
  out, exited, done (no trade today).
- **A chart** of today's index closes, with the opening-range box, the buy
  and sell lines, the stop-loss line, and the entry marked.
- **The option bought**: strike, Call or Put, expiry, lots, and its live
  price (once a `--broker-chain` or `--broker-ltp` file has one).
- **Today's trades**, with each one's profit and loss and the day's total.
- **The settings panel** (below) and the **paper/live switch**.

`serve` itself never fetches data or calls Dhan - it only reads what
`check --write` already saved and writes `config.json` when you change a
setting. Run `check` (by hand, or on a `/loop`) alongside it to keep the
page moving. No `serve` running? `dashboard --write` writes a static
`trader-in/orb/dashboard.html` you can open directly; it self-refreshes
every 30 seconds but only shows what the last `check --write` saved.

## Settings panel

| setting | flag | default |
| --- | --- | --- |
| Opening range time | `--or-minutes` | 30 (minutes from 09:15) |
| Buffer | `--buffer` | 40 (%) |
| Stop-loss | `--stop-loss-mode` | `range_edge` (the opening range's own high/low); `opposite_line` is the other option |
| Exit time | `--exit-time` | 15:15 |
| No new trade after | `--no-new-trade-after` | 15:00 |
| Number of lots | `--lots` | 1 |
| Lot size | `--lot-size` | unset - NSE revises NIFTY's lot size; set the current one, or pull it from a `--broker-chain` file, before you trust any rupee P&L or send a real order |
| Strike spacing | `--strike-step` | 50 (NIFTY's step; most stocks need a smaller one) |
| Symbol | `--underlying` (persistent) or `--symbol` (one run) | `NIFTY` |
| Expiry | `--expiry` | `this_week`; `next_week` picks next week's |
| Cost per trade | `--cost-points` | 1.5 (index points, rule 8) |

`config set` validates everything (`no_new_trade_after` can't be after
`exit_time`, times must be real IST times, percentages and counts must make
sense) and refuses to save anything broken. `--underlying` sets the
default symbol persistently; `--symbol` on any other command overrides it
for that one run without changing the saved default.

## Trying it on a stock instead of NIFTY

Every command (`check`, `fill`, `trades`, `dashboard`, `serve`) takes
`--symbol SYMBOL` - e.g. `--symbol FIVESTAR` - to run the same 8 rules on
that NSE stock's 1-minute candles instead of the NIFTY 50 index. With no
broker bars file, data falls back to free Yahoo (`SYMBOL.NS`; NIFTY,
BANKNIFTY, FINNIFTY, MIDCPNIFTY and SENSEX resolve to their index tickers
instead). Each symbol gets its own state file
(`trader-in/orb/day-<SYMBOL>-<date>.json`; NIFTY alone keeps the original
unsuffixed name) and its own line in `trades.json`, so running FIVESTAR
never touches NIFTY's own day or trade history.

**Before you trust an options trade on a stock, check its expiry.** The
Nifty 50 has a weekly expiry; most individual NSE stocks only have
**monthly** F&O expiry (the last Thursday), not weekly - `--expiry
next_week` or the weekday-guess fallback will be wrong for one. Pass a
real `--broker-expiry` file from your Dhan MCP so the expiry actually
comes from the exchange instead of being guessed; `check`'s own ticket
flags this in plain words when it has guessed on a non-index symbol.
Also confirm the stock actually has NSE F&O (options) at all, and set its
own strike spacing with `config set --strike-step` - NIFTY's 50-point
step is wrong for most stocks.

## Example: RELIANCE... no, NIFTY, 2026-10-19

Range 09:15-09:45: high 24,012, low 23,988 (a 24-point range). Buffer 40% =
9.6 points: buy line 24,021.60, sell line 23,978.40. The 09:45 bar closes at
24,050, above the buy line: bullish. Entry is the open of the 09:46 candle,
24,050.00. Stop-loss (range_edge) is the range low, 23,988.00 - 62 points of
risk on the index. ATM strike 24,050 (strike_step 50): NIFTY 24050 CE,
this week's expiry. It runs without the stop hitting; at 15:15 the index is
24,224.50: exit on time, +174.5 index points gross, +173.0 net of the 1.5
point cost. The option itself went from a filled 142.35 to 210.80: +68.45
points, ₹5,133.75 on one lot of 75 (check the live lot size). One trade,
done for the day.

## What it never does

It never calls Dhan's API itself - every byte of market data and every
order field comes from a file Claude saved from the connected MCP (or
free Yahoo index bars, data only, never for orders). It never places a
live order on its own: `check` only ever prints the ticket; a human-driven
Claude call to the MCP, behind its own "Needs approval" card, is what
actually sends one. It never takes a second trade once one has filled
today, never moves a stop, never sets a target, never shorts the index, and
never writes or sells an option naked.

## Safety

- Education and tooling, not financial advice. Not tax advice. You can lose
  money; SEBI's own study found most individual intraday traders in India
  lose money in the cash segment, and options are a leveraged, faster way
  to lose it.
- Paper trading is the default and stays the default until you explicitly
  confirm the switch, on the command line or on the dashboard. Switching
  back to paper never needs confirming.
- Live orders only ever go out through your own connected Dhan MCP, with
  that connector's order tool set to "Needs approval" - never "Always
  allow" - so Claude's own Allow once / Deny card is the last human check
  on every order this tool ever proposes.
- Dhan's client ID and access token live in the MCP server's own
  environment variables or connector settings, never in the chat and never
  in `trader-in/`.
- Long options only. No index shorting, no naked option writing, no margin
  beyond what buying an option itself requires.
- `stop_loss_mode` has two readings of "the other side of the range" -
  check which one is actually yours before you go live; a misread stop is a
  bigger loss than the rule intended.
- NIFTY's lot size changes when NSE revises it. Set `lot_size` yourself (or
  pull it from a `--broker-chain` file) - an unset or stale lot size means
  the dashboard's rupee P&L, and any live order's quantity, can be wrong.
- The weekly-expiry fallback (no `--broker-expiry` file) is a guess from a
  weekday, not a lookup: it says so every time it is used. Confirm the real
  expiry against Dhan before a live order.
- Yahoo's free index data is unofficial, index-only, and can lag; it has no
  option prices, so paper fills still need a real Dhan quote to be
  realistic, and live orders always need the real `security_id` from a
  `--broker-chain` file.
