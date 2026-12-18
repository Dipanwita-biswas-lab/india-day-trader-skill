# sector.py

A sector-concentration check: builds a map from each NIFTY 500 symbol to its
NSE-assigned macro sector, then lets `india-risk` block a 3rd same-sector
position before it happens, not after.

Not one of the pack's 11 official skills - like `tools/perflog` and
`tools/regime`, it carries no `SKILL.md` and isn't part of the plugin
manifest, so it stays out of the `test_repo.py` identity checks. A plain
internal tool, called by path the same way the scheduled tasks call
`india-budget/size.py`.

```bash
python3 tools/sector/sector.py build --write             # -> trader-in/sector_map.json
python3 tools/sector/sector.py build --offline FILE       # no network (tests)
python3 tools/sector/sector.py check --symbol WIPRO       # read-only look, no order involved
```

`build` fetches NSE's own `ind_nifty500list.csv`
(`nsearchives.nseindia.com`, the browser user agent first, then the pack's
own - the archives host drops one or the other at times, the same retry
`india-scanner`'s universe builder uses) and writes
`{"fetched", "source", "symbols", "map": {SYMBOL: sector}}` to
`trader-in/sector_map.json` (default). That one NSE file already carries an
`Industry` column for all 500 of its constituents - 20 macro sectors such as
Information Technology, Financial Services, Oil Gas & Consumable Fuels,
Healthcare, Capital Goods. A symbol outside the NIFTY 500 (most small and
micro caps) is simply not a key in the map; every reader of this file treats
that as "sector unknown", never a guess.

`check` is a standalone, read-only look at one candidate symbol against your
current holdings (`trader-in/portfolio.json`) and the sector cap, without
touching or building a real order - the same count `india-risk` uses, so you
can ask "would a 3rd IT buy get blocked" before you even reach
`india-budget`. It does not block anything itself.

**The real enforcement is in `india-risk/check.py`.** Once a sector map
exists, pass it to `check.py` with `--sector-map` (default
`trader-in/sector_map.json`); a fresh buy that would push your same-sector
position count at or over `max_positions_per_sector` in `config.json`
(default 2 - so a 3rd position in one sector is blocked, the 1st and 2nd are
not) is blocked like any other risk rule. No map given at all is a plain
top-level warning ("sector concentration was not checked"), never a silent
skip. A symbol outside the map is noted once per order, not blocked - too
common (most of the NSE is outside the NIFTY 500) to treat as an error.

Tests: `tests/test_sector.py` (this tool, offline against a real
`ind_nifty500list.csv` fixture taken 2026-12-18,
`tests/fixtures/india-sector/`) and the `SectorConcentration` tests in
`tests/test_risk.py` (the `india-risk/check.py` enforcement itself).

Education and tooling, not financial advice.
