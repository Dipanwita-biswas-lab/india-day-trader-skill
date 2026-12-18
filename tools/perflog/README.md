# perf_log.py

A running performance log for the paper-trading automation this fork added
on top of the pack (the 9:50 AM / hourly / 3:20 PM scheduled tasks).

Not one of the pack's 11 official skills - it carries no `SKILL.md` and
isn't part of the plugin manifest, so it stays out of the `test_repo.py`
identity checks for the 11-skill pack. It's a plain internal tool the
scheduled tasks call by path, the same way they call `india-budget/size.py`
or `india-broker/ticket.py`.

```bash
python3 tools/perflog/perf_log.py record --symbol PIRAMALFIN --qty 13 \
  --entry 1793.70 --exit 1832.10 --reason flat-by --date 2026-12-18
python3 tools/perflog/perf_log.py summary
```

See the module docstring in `perf_log.py` for what it reads/writes and how
net P&L is estimated. Tests: `tests/test_perflog.py`.
