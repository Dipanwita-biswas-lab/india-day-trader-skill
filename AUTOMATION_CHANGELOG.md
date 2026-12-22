# Automation changelog

Scheduled-task prompts (the 9:50 AM and hourly pipeline) are edited through
Claude Code Remote's trigger API, not through this repository, so a change
to their *live behavior* never shows up in `git log`. This file is the
record of those changes: what changed, why, what evidence there was at the
time, and exactly how to undo it. Add an entry here whenever a scheduled
task's actual behavior changes, even when the underlying code change is
also a normal git commit.

## 2026-12-22 — `india-entry --require-vwap` turned on in the live pipeline

**Code change (tracked normally):** commit `b3d53f2` adds `--require-vwap`
to `india-entry/entry.py` as an opt-in flag, off by default. It requires the
trigger bar's close to also be above the session's own cumulative VWAP
(volume-weighted average price since 9:15: `(high+low+close)/3` weighted by
volume, from the same bars already fetched). A bar that clears the opening
range but is still under VWAP is treated like a thin-volume bar: skipped,
keep waiting for a later one.

**Live pipeline change (this file's reason for existing):** the 9:50 AM
task (`trig_01X49W1TWdJMS2YThPRcSADA`, step 1) and the hourly late-trigger
re-check (`trig_01JJxzHUZw6rQQeXoZK2JEoN`, Part 2 step 1) now call
`entry.py check SYM --buffer-pct 40 --require-vwap --write` instead of the
same command without `--require-vwap`.

**Evidence at the time this was turned on:** retroactively re-ran the new
flag against all 5 real trades logged so far —

| Symbol | Date | Trigger | Close | VWAP at that bar | Cleared VWAP? |
|---|---|---|---|---|---|
| AZAD | 2026-12-21 | 9:40 AM | 2918.00 | 2875.68 | yes |
| AFFLE | 2026-12-21 | 9:50 AM | 1587.40 | 1554.93 | yes |
| PIRAMALFIN | 2026-12-18 | 9:55 AM | 1793.70 | 1763.72 | yes |
| BBOX | 2026-12-18 | 9:35 AM | 1105.65 | 1078.85 | yes |
| NATCOPHARM | 2026-12-18 | 10:15 AM | 853.20 | 847.39 | yes |

All 5 already cleared VWAP at their real trigger moment, so this flag would
have changed **nothing** about any of these 5 trades — same symbol, same
bar, same price, every time. In plain terms: **not yet proven to help** (it
has never actually filtered out a real trade in this pack's history), but
also **shown not to hurt** on the only real history available — turning it
on could not have made any of the 5 real outcomes worse.

Separately, the two real losses in this set (AZAD, AFFLE) were root-caused
in the 2026-12-22 chat record to a choppy/non-trending regime on those
days, not to a weak or thin breakout. VWAP confirmation targets a different
failure mode (a breakout that most of the day's real volume never actually
supported) than what caused those two losses — so this change should not be
expected, by itself, to have prevented them. It is a reasonable, standard
addition with no demonstrated downside yet, not a proven fix for the two
known losses.

**How to roll this back.** No code revert is needed — `--require-vwap` is
opt-in and does nothing unless a caller passes it, so "rolling back" means
only removing it from the two live trigger prompts:
1. `update_trigger` on `trig_01X49W1TWdJMS2YThPRcSADA`: in step 1 of the
   per-candidate loop, change `entry.py check SYM --buffer-pct 40
   --require-vwap --write` back to `entry.py check SYM --buffer-pct 40
   --write`.
2. `update_trigger` on `trig_01JJxzHUZw6rQQeXoZK2JEoN`: make the same edit
   in Part 2, step 1.
3. That's the whole rollback. `b3d53f2` can stay in git untouched either
   way; it only adds an inert flag.

**When to reconsider:** watch for a pattern, not a single day. If triggers
that pass VWAP keep losing at about the same rate as the "waiting... under
its own VWAP" cases that later turn into real (later) triggers, the filter
isn't adding anything — roll it back per the steps above. If VWAP-failing
bars that later clear it tend to win more often than ones that never needed
the extra confirmation, that's a sign it is working as intended. Keeping
this log up to date is what makes that comparison possible later.
