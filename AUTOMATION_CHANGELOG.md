# Automation changelog

Scheduled-task prompts (the 9:50 AM and hourly pipeline) are edited through
Claude Code Remote's trigger API, not through this repository, so a change
to their *live behavior* never shows up in `git log`. This file is the
record of those changes: what changed, why, what evidence there was at the
time, and exactly how to undo it. Add an entry here whenever a scheduled
task's actual behavior changes, even when the underlying code change is
also a normal git commit.

## 2026-12-22: `india-entry --require-vwap` turned on in the live pipeline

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
flag against all 5 real trades logged so far:

| Symbol | Date | Trigger | Close | VWAP at that bar | Cleared VWAP? |
|---|---|---|---|---|---|
| AZAD | 2026-12-21 | 9:40 AM | 2918.00 | 2875.68 | yes |
| AFFLE | 2026-12-21 | 9:50 AM | 1587.40 | 1554.93 | yes |
| PIRAMALFIN | 2026-12-18 | 9:55 AM | 1793.70 | 1763.72 | yes |
| BBOX | 2026-12-18 | 9:35 AM | 1105.65 | 1078.85 | yes |
| NATCOPHARM | 2026-12-18 | 10:15 AM | 853.20 | 847.39 | yes |

All 5 already cleared VWAP at their real trigger moment, so this flag would
have changed **nothing** about any of these 5 trades: same symbol, same
bar, same price, every time. In plain terms: **not yet proven to help** (it
has never actually filtered out a real trade in this pack's history), but
also **shown not to hurt** on the only real history available: turning it
on could not have made any of the 5 real outcomes worse.

Separately, the two real losses in this set (AZAD, AFFLE) were root-caused
in the 2026-12-22 chat record to a choppy/non-trending regime on those
days, not to a weak or thin breakout. VWAP confirmation targets a different
failure mode (a breakout that most of the day's real volume never actually
supported) than what caused those two losses, so this change should not be
expected, by itself, to have prevented them. It is a reasonable, standard
addition with no demonstrated downside yet, not a proven fix for the two
known losses.

**How to roll this back.** No code revert is needed: `--require-vwap` is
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
isn't adding anything, roll it back per the steps above. If VWAP-failing
bars that later clear it tend to win more often than ones that never needed
the extra confirmation, that's a sign it is working as intended. Keeping
this log up to date is what makes that comparison possible later.

## 2026-12-22: Zerodha charges now auto-refresh every ~3 months

**Code change (tracked normally):** `tools/charges/charges.py` (new) fetches
and parses the real "Equity" table from zerodha.com/charges and writes
`trader-in/charges.json`. `india-budget/size.py` and
`india-timemachine/timemachine.py` both gained a `load_charge_rates()` and a
`rates=None` parameter on `charges()` (and everything that calls it down to
`run_plan`/`compute`): when that file exists and is under 100 days old, its
rates are used instead of the hardcoded 2026-10 table; missing, stale
(over 100 days) or unreadable silently falls back to the old hardcoded
numbers, with a one-line "Note:" on stderr saying why. No existing caller
or test that doesn't pass `rates`/`--charges` changes behavior at all.

**Why:** fetching the real page on 2026-12-22 found the hardcoded NSE
transaction charge (0.00297%) is stale - Zerodha's actual current rate is
0.00307%. Every other hardcoded rate (brokerage, STT, SEBI, stamp duty,
GST, BSE transaction charge) matched exactly. A small, real, silently
accumulating sizing/simulation error, with no way to notice it without
fetching.

**Live pipeline change:** the 9:50 AM task
(`trig_01X49W1TWdJMS2YThPRcSADA`) now runs `python3
tools/charges/charges.py check` once a day (mirroring its existing 7-day
sector-map freshness check) and refetches with `fetch --write` if the file
is missing or stale. `tools/autopilot/autopilot.py` (which both scheduled
tasks call for every candidate) shells out to `size.py`/`timemachine.py`
with their defaults, so it picks up `trader-in/charges.json` automatically,
no autopilot.py change needed.

**Evidence:** the fetch tool's parser was checked field-by-field against
the real saved page (`tests/fixtures/india-charges/`) and against hand
calculations; see `tests/test_charges.py` (22 tests: parsing, the one real
discrepancy above, `fetch`/`check` CLI behavior, and `load_charge_rates()`'s
fresh/stale/missing/malformed paths in both `size.py` and `timemachine.py`).
Not yet validated against real trade outcomes (it is a cost-accounting
correction, not a signal change, so there is no "did it help" question the
way there was for VWAP above) - it makes every sizing and simulation
number very slightly more accurate, nothing else.

**How to roll this back:**
1. Code: `rates=None` is the default everywhere, so simply deleting
   `trader-in/charges.json` (gitignored, not tracked) makes every call
   fall straight back to the hardcoded table - no code revert needed.
2. Live pipeline: `update_trigger` on `trig_01X49W1TWdJMS2YThPRcSADA` to
   remove the "Also make sure the Zerodha charges file is fresh..."
   paragraph, so it stops refetching automatically (the file, if present,
   would still be read until it goes stale and is never refreshed again).
3. To fully revert the feature: `git revert` the commit that added
   `tools/charges/charges.py` and the `size.py`/`timemachine.py` changes.

**When to reconsider:** if Zerodha changes its published page's layout and
`tools/charges/charges.py fetch` starts raising `ChargesError` instead of
updating the file, that's a parser break, not a rates problem - the
pipeline keeps working on the built-in rates either way (it never blocks
on this), so there is no urgency, but the quarterly refresh silently stops
until the parser is fixed.

## 2026-12-22: block-bootstrapped Monte Carlo in the Time Machine

**Code change (tracked normally):** `india-timemachine/timemachine.py`'s
`simulate()` used to draw each 5-minute bar of a replay independently (one
random past session's bar i, for every i, reshuffled every 5 minutes). It
now draws `--block-bars` (default 4, ~20 minutes) consecutive bars from one
past session at a time (`build_block_pool()`, replacing `build_pool()`), so
a replay keeps a real day's own momentum and volatility clustering instead
of resetting it every bar. `--block-bars 1` reproduces the exact old
independent-bar numbers (pinned in `tests/test_timemachine.py`'s
`test_block_bars_one_reproduces_the_pre_2026_12_22_numbers`).

**Why:** this was the confirmed Priority-1 gap from the 2026-12-22 audit -
independent-bar resampling cannot represent a trending or choppy day as a
whole, so it understates how far a real bad (or good) stretch can run,
which means it understates real tail risk. `tests/test_timemachine.py`'s
`BlockBootstrap.test_block_bootstrap_widens_the_tails_on_a_two_regime_pool`
demonstrates this concretely on a synthetic two-regime pool: the 5-95
percentile spread of final prices is well over 1.8x wider with blocks than
with independent bars, for the same underlying data.

**Live pipeline change:** `tools/autopilot/autopilot.py` shells out to
`timemachine.py run` with no `--block-bars` flag, so every autopilot
run (both scheduled tasks, every candidate) now uses the new block-drawn
simulation by default - this changes the win-probability and
expected-R-net numbers that decide `ready` vs `marginal` for every future
candidate, not just a one-off number.

**Evidence at the time this was turned on:** re-ran the real plans for all
5 logged trades (AZAD, AFFLE, PIRAMALFIN, BBOX, NATCOPHARM) through
`timemachine.py run` both ways (`--block-bars 1` = old, default = new):

| Symbol | p_target old -> new | p_stop old -> new | avg_R_net old -> new |
|---|---|---|---|
| AZAD | 0.0005 -> 0.0004 | 0.0097 -> 0.0100 | -0.027 -> -0.030 |
| AFFLE | 0.0000 -> 0.0002 | 0.0017 -> 0.0019 | -0.049 -> -0.048 |
| PIRAMALFIN | 0.0015 -> 0.0030 | 0.0727 -> 0.0686 | -0.051 -> -0.056 |
| BBOX | 0.0008 -> 0.0019 | 0.0507 -> 0.0433 | -0.029 -> -0.028 |
| NATCOPHARM | 0.0096 -> 0.0105 | 0.0858 -> 0.0601 | -0.123 -> -0.137 |

The shifts are small and go in both directions (none of these 5 real
plans was close enough to the ready/marginal expectancy floor for this to
flip a verdict) - this is a correction to how faithfully the simulator
models real volatility clustering, not a change expected to make past
real verdicts look better or worse on its own.

**How to roll this back:**
1. Live pipeline: add `--block-bars 1` to the `autopilot.py run` call in
   both scheduled tasks (`trig_01X49W1TWdJMS2YThPRcSADA` and
   `trig_01JJxzHUZw6rQQeXoZK2JEoN`) to go back to the old independent-bar
   draw exactly (pinned by the test above), with no code change.
2. To remove the feature entirely: `git revert` the commit that changed
   `build_pool`/`simulate` in `india-timemachine/timemachine.py`.

**When to reconsider:** watch avg_R_net and the win probabilities on real
triggers over the next few weeks. If they come out consistently more
pessimistic than the old numbers turned out to be in hindsight (fewer
real wins than block-bootstrapped probabilities implied), the block length
(default 4 bars) may be too long for this pack's setups and is worth
shortening; if real outcomes are more volatile than even the new numbers
suggest, it may need lengthening. `--block-bars` is a CLI flag specifically
so this can be tuned without a code change.
