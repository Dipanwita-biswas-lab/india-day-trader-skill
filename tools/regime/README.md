# regime.py

A market-regime filter: NIFTY 50's own trend and India VIX's own level, read
once before you scan rather than left for each individual stock's chart to
answer on its own.

Not one of the pack's 11 official skills - like `tools/perflog`, it carries
no `SKILL.md` and isn't part of the plugin manifest, so it stays out of the
`test_repo.py` identity checks. A plain internal tool, called by path the
same way the scheduled tasks call `india-budget/size.py`.

```bash
python3 tools/regime/regime.py check                    # prints the report
python3 tools/regime/regime.py check --write             # -> trader-in/regime.json
python3 tools/regime/regime.py check --json
```

`check` fetches about 6 months of NIFTY 50 (`^NSEI`) and India VIX
(`^INDIAVIX`) daily closes from Yahoo (free, can lag - the same v8 chart
endpoint and query1/query2 retry the rest of the pack uses), then works out:

- **NIFTY's trend**: `uptrend` when the last close sits above both its
  20-day and 50-day averages (and those two averages are themselves in the
  right order), `downtrend` the mirror of that, `choppy` otherwise - plus
  1/5/20-day % change and how many of the last 5 and 10 sessions closed up.
- **India VIX's level**: a commonly-cited band (roughly: under 13 calm,
  13-18 normal, 18-25 elevated, 25+ high - not a universal constant, India
  VIX's own range drifts across years) alongside VIX's own 20-day average,
  so an absolute number is never the only word on it.

The two combine into one `regime` label (`uptrend-calm`, `uptrend-volatile`,
`downtrend`, `choppy`) and a plain-English note - e.g. a long breakout found
by `india-scanner` while NIFTY itself is in a downtrend is a different trade
from the same chart on a day NIFTY is climbing, even though the chart looks
identical either way.

**A lens, not a rule.** This never blocks an order itself - `india-risk`
still passes or blocks each one on its own terms, independent of this
file. Read it alongside a scan, not instead of one: NIFTY or VIX can
reverse the same session this says to trade.

Tests: `tests/test_regime.py`, offline against a real NIFTY 50 / India VIX
fixture pair taken 2026-12-18 (`tests/fixtures/india-regime/`).

Education and tooling, not financial advice.
