# perf_log.py

A running performance log for the paper-trading automation this fork added
on top of the pack (the 9:50 AM / hourly / 3:20 PM scheduled tasks).

Not one of the pack's 12 official skills (`india-orb` included) - it carries
no `SKILL.md` and isn't part of the plugin manifest, so it stays out of the
`test_repo.py` identity checks. It's a plain internal tool the scheduled
tasks call by path, the same way they call `india-budget/size.py` or
`india-broker/ticket.py`.

```bash
python3 tools/perflog/perf_log.py record --symbol PIRAMALFIN --qty 13 \
  --entry 1793.70 --exit 1832.10 --reason flat-by --date 2026-12-18
python3 tools/perflog/perf_log.py summary
python3 tools/perflog/perf_log.py chart     # trader-in/equity-curve.html
```

`record` looks up the trade's setup (e.g. `orb`, `level`) from
`trader-in/plan-<SYMBOL>.json`'s own `setup` field unless `--setup`
overrides it, so results can be broken down by setup, not just totalled.

`summary` prints, beyond the day-by-day running total: win rate, average
P&L, average R multiple (gross price move, and net of charges when known),
expectancy (win% x avg win - loss% x avg loss, in both rupees and R), and a
breakdown by setup type - so "am I profitable, and why" has an answer
instead of a single running total.

`chart` renders the equity curve (cumulative P&L after each closed trade)
as a standalone, self-contained HTML file: inline SVG, no external
libraries or network calls, light/dark via `prefers-color-scheme`.

See the module docstring in `perf_log.py` for what it reads/writes and how
net P&L is estimated. Tests: `tests/test_perflog.py`.
