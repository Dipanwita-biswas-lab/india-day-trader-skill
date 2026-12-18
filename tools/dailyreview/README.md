# daily_review.py

One command that answers "how did today actually go", instead of four.

Not one of the pack's 12 official skills - like `tools/perflog`, `tools/regime`
and `tools/sector`, it carries no `SKILL.md` and isn't part of the plugin
manifest, so it stays out of the `test_repo.py` identity checks. A plain
internal tool, called by path the same way the scheduled tasks call
`india-budget/size.py`.

```bash
python3 tools/dailyreview/daily_review.py run
python3 tools/dailyreview/daily_review.py run --date 2026-10-19
python3 tools/dailyreview/daily_review.py run --write     # -> trader-in/daily-review.json
```

It makes no network call and writes no state of its own beyond the optional
`--write`. It only reads four files the rest of the pack already produces,
each independently optional - a missing or stale one is noted in the review,
never an error:

- **`trader-in/performance.json`** (`tools/perflog/perf_log.py record`) -
  today's closed trades: win/loss/flat count, net P&L, average R, and the
  current consecutive-loss streak (the same count `india-risk`'s circuit
  breaker uses, read back here rather than recomputed differently).
- **`trader-in/regime.json`** (`tools/regime/regime.py check --write`) -
  today's market regime, if it was actually run today; a `regime.json` left
  over from an earlier day is marked **stale**, never shown as current.
- **`trader-in/state/broker.json`** (`india-broker/ticket.py`) - orders
  actually placed today, split into entries and exits, with which symbols.
- **`trader-in/state/risk.json`** (`india-risk/check.py`) - the most recent
  check's pass/block counts and any `BLOCK` reasons, if that check ran
  today (this file is overwritten on every `check.py` run, so it only ever
  shows the *last* check of the day, not a running count).

Each file's path can be overridden (`--performance-log`, `--regime-log`,
`--broker-state`, `--risk-log`) for testing or a non-default `trader-in/`.

A read-only summary: it changes nothing itself, so running it twice a day
is free. Tests: `tests/test_dailyreview.py`.

Education and tooling, not financial advice.
