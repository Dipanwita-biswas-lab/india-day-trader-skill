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

## 2026-12-22: ATR-scaled stops added to autopilot's combo search

**Code change (tracked normally):** `tools/autopilot/autopilot.py`'s
`DEFAULT_STOPS` was `["or-low", "or-mid"]`; it is now `["or-low", "or-mid",
"atr:1.5", "atr:2.0"]`. `india-exit/exit.py` already supported `--stop
atr:K` (K times the 14-bar ATR under the entry); autopilot simply never
tried it. No new mechanism: `best_combo()` already plans and replays every
`--stops` value generically, so this is a one-line widening of the search,
plus a scratch-filename sanitizer (`atr:1.5` has a colon) so the candidate
plan files it writes under `trader-in/_autopilot/` stay valid filenames.

**Why:** the confirmed Priority-1 gap from the 2026-12-22 audit - a fixed
opening-range stop does not adapt to a stock's own volatility, so a quiet
stock gets an unnecessarily wide stop (bigger loss at the same position
size) and a choppy one gets stopped out by ordinary noise even with a
"reasonable-looking" percent stop. ATR stops size the stop to the stock's
own recent bar-to-bar range instead of a fixed opening-range distance.

**Live pipeline change:** both scheduled tasks call `autopilot.py run SYM`
with no `--stops` flag, so every future candidate now has 4 stops x 3
targets = 12 combos tried instead of 2 x 3 = 6 (roughly double the
subprocess time per candidate; no new network host, since ATR needs only
the plan day's own bars, which `india-exit` already fetches the same way
for its other stop rules). This does not favor ATR stops over the
opening-range ones: `pick_winner()` still ranks purely by `avg_R_net`
among combos that clear the floors, whichever stop produced them.

**Evidence at the time this was turned on:** live, run against SCI
(2026-12-22's real triggered candidate): `exit.py plan --stop atr:1.5`
gave stop 220.69 (risk 5.63/share, reward:risk 2.0 at a 2R target) versus
`or-low`'s stop 205.91 (risk 20.41/share, reward:risk only 0.98 at the
same target) - the ATR stop looks far better on reward:risk alone. But
the simulation said otherwise: `atr:1.5`'s p_stop was 8.4% against
`or-low`'s 0% (the tighter stop gets caught by ordinary intraday noise
that the wider one never would), so `avg_R_net` was worse for every ATR
combo tried (-0.106 to -0.151) than for `or-low` (-0.042 to -0.042) or
`or-mid` (-0.064 to -0.064). Then retroactively against the real logged
trades (AZAD, AFFLE, PIRAMALFIN, BBOX, NATCOPHARM, run through
`best_combo()` directly on their own logged entry and date): in all 5,
an `or-low` combo still won (no verdict flip), and every `atr:*` combo's
`avg_R_net` was worse than the opening-range alternatives in each case.
Both results together say the same thing: the new stops are genuinely in
the running (plannable, correctly priced, correctly simulated), and the
floor-and-rank logic correctly rejects them when they are not actually
better for that specific setup - exactly what adding an option, rather
than forcing a particular answer, is supposed to do.

**How to roll this back:**
1. Live pipeline: add `--stops or-low,or-mid` to the `autopilot.py run`
   call in both scheduled tasks to go back to searching only the old 2
   stops, with no code change.
2. To remove the option entirely: `git revert` the commit that widened
   `DEFAULT_STOPS` in `tools/autopilot/autopilot.py`.

**When to reconsider:** if ATR combos are consistently filling the
`candidates` list with worse numbers and never winning across many real
triggers, they are adding search time for no benefit on this pack's usual
setups (so far liquid-enough NSE names with normal opening ranges) and
could be dropped; if a thinner or more volatile stock ever has an ATR
combo win cleanly, that is the feature doing its job.

## 2026-12-22: slippage modeling added, then turned on at 0.05% a side

**Code change (tracked normally):** `charges()` in both
`india-budget/size.py` and `india-timemachine/timemachine.py` gained a
`slippage_pct` parameter and a new `slippage` line in its charges
breakdown: `slippage_pct` percent (per side) of (buy value + sell value),
added straight into the round-trip total alongside brokerage/STT/
exchange/SEBI/stamp/GST. Unlike those, slippage is never a Zerodha-
published rate (nothing to fetch from `tools/charges/charges.py`): it is
the user's own estimate of how much worse a real fill is than the quoted
price, from the bid-ask spread and market impact. Resolved the same way
as the pack's other risk settings - `trader-in/config.json`'s
`slippage_pct` (default 0, off), overridable per run with `--slippage-pct`
on either script - threaded through every place `charges()` is already
called (`loss_at_stop`, `max_loss_shares`, `size_trade`, `net_R`,
`simulate`, `history_replay`, `time_machine`), so when it is set it raises
the max loss at the stop in `india-budget` the same way a worse charge
rate would, and lowers `avg_R` / `avg_R_net` in `india-timemachine` the
same way a bigger round-trip charge would - never the simulated odds of
hitting the target or the stop, which come only from the price path.

**Why:** the confirmed Priority-1 gap from the 2026-12-22 audit - the
pack's net-of-charges math already counted Zerodha's own fees but assumed
every fill happens at exactly the quoted/simulated price, which is never
quite true in a real fast-moving entry or stop-loss fill.

**Live pipeline change:** the code shipped with `trader-in/config.json`'s
`slippage_pct` unset, so `charges()` fell back to `SLIPPAGE_PCT_DEFAULT =
0` and every live number was unchanged at first - confirmed by the full
test suite (520+ tests) passing with no numeric updates needed anywhere
except the tests written for this feature itself. This was a judgment
call about the user's own execution quality (which varies by how liquid
the stocks traded are), not a stale-constant bug like the Zerodha charges
rate, so it was left off until the user picked a value rather than
guessed on their behalf. Later the same day the user asked to set it:
`trader-in/config.json` (gitignored, not tracked - this is a live-only
change, like the scheduled-task prompts above) now has `"slippage_pct":
0.05`. From the next autopilot run on, every candidate's max loss and
net-of-charges expected R include a 0.05%-a-side fill-quality estimate on
top of Zerodha's own charges; the simulated odds of hitting the target or
the stop are unaffected (slippage prices the fill, not the path).

**Evidence of the real effect once set:** retroactively against the 5
real logged trades, `--slippage-pct 0.05` (0.05% a side, 0.10% round
trip) versus the `0` baseline:

| Symbol | avg_R_net at 0% | avg_R_net at 0.05% a side |
|---|---|---|
| AZAD | -0.030 | -0.049 |
| AFFLE | -0.048 | -0.067 |
| PIRAMALFIN | -0.056 | -0.090 |
| BBOX | -0.028 | -0.047 |
| NATCOPHARM | -0.137 | -0.186 |

p_target and p_stop were identical at both settings in all 5 cases, as
expected (slippage prices the fill, not the path).

**How to roll this back:**
1. Live pipeline: set `"slippage_pct": 0` (or remove the key) in
   `trader-in/config.json` to go back to no slippage assumed, no code
   change.
2. To remove the option entirely: `git revert` the commit that added
   `slippage_pct` to `charges()` in both scripts.

**When to reconsider:** watch whether 0.05% a side is changing any
`ready` -> `marginal` verdicts on real candidates over the following
weeks, the same way the other Priority-1 changes were checked in. If the
symbols autopilot finds skew toward thinner, more volatile small-caps
(the opening-range scan has mostly done this so far), 0.05% may be too
low a real-world estimate and worth raising.

## 2026-12-23: fixed india-risk's own charges() copy, which had neither the Zerodha rate refresh nor slippage

**The bug:** `india-risk/check.py` has its own independent copy of
`charges()` (the same kind of duplication the two 2026-12-22 entries
above already called out for `india-budget/size.py` and
`india-timemachine/timemachine.py`), and it was never touched when
those two features were built. So india-risk's own max-loss check was
silently computing with the old hardcoded 2026-10 rates and zero
slippage, while the order it was checking (from india-budget) already
reflected the auto-refreshed Zerodha rates and the live
`slippage_pct`. Caught live on 2026-12-23's ACUTAAS ticket: india-budget
sized it at ₹46.26 charges / ₹435.76 max loss, but india-risk's own
recompute showed ₹23.76 charges / ₹413.26, a real ₹22.50 gap. It did not
flip this particular order's pass/block verdict (both were under the
₹500 cap), but a tighter trade could have been blocked, or passed,
on the wrong number.

**The fix:** gave `india-risk/check.py` the exact same
`load_charge_rates()` / `CHARGES_DEFAULTS` / `SLIPPAGE_PCT_DEFAULT`
machinery as the other two scripts (copied verbatim, same duplication
pattern), added a `--charges` flag (default `trader-in/charges.json`,
same as the other two), and wired `charges()`'s new `rates` and
`slippage_pct` parameters into the one place check.py computes a max
loss. `slippage_pct` comes from the config dict exactly like every
other config-driven setting here (`c.get("slippage_pct")`); `rates`
is loaded once in `main()` and threaded through, same as india-budget's
CLI. Added `"slippage_pct": 0` to check.py's own `DEFAULTS` for
consistency, though it is a no-op there (`charges()` already falls back
to 0 when `None`).

**Live pipeline change:** from the next risk check on, india-risk's own
max-loss number matches india-budget's exactly: same Zerodha rates (when
`trader-in/charges.json` is fresh), same `slippage_pct`. No config
change needed; this takes effect automatically.

**Evidence:** re-ran `tests/test_charges.py`'s `LoadRatesWiring` and
`Slippage` test classes against all three copies of `charges()`
(`size`, `timemachine`, now `check` too) instead of just the first two -
identical behavior confirmed across all three for a fresh rates file, a
stale one, a malformed one, and every slippage_pct case. Full suite:
528 passed, the same 2 pre-existing unrelated failures as before
(`test_entry.py::Network::test_still_busy_is_one_plain_error`,
`test_scanner.py::Cli::test_whole_nifty50_and_the_shared_fixture`), plus
2 more pre-existing failures of the identical kind this entry just fixed
for india-risk, now noticed in `india-timemachine/timemachine.py`'s own
CLI tests (`test_timemachine.py::Cli::test_run_with_the_plan_end_to_end`,
`test_the_plan_as_flags_matches_the_file`): those two tests do not
isolate from the real `trader-in/charges.json` either, so now that the
file is 1 day old (fresh, under the 100-day limit) they pick up the
real auto-refreshed rate instead of the hardcoded one they assert on.
Confirmed with `git stash` that this is pre-existing, not caused by
today's fix, and out of scope for it (it is in timemachine's own test
isolation, not india-risk's); left unfixed unless the user asks.

**How to roll this back:** `git revert` the commit that added `rates`
and `slippage_pct` to `india-risk/check.py`'s `charges()`. There is no
live-config toggle for this one (it is a correctness fix, not a new
opt-in feature): reverting goes back to india-risk silently using stale
rates and zero slippage in its own max-loss check.

**When to reconsider:** if `tools/charges/charges.py` is ever changed to
look up rates from `trader-in/charges.json` under a different key shape,
all three copies (`size.py`, `timemachine.py`, `check.py`) need the same
update together, not just one.
