# autopilot.py

Entry through risk-check, automatically - for every stop/target combo it
tries, it asks india-timemachine "if I actually took this trade, what would
10,000 replays of today say", and keeps the one with the best net-of-charges
expected R. Stops short of the order every time.

Not one of the pack's 11 official skills - like `tools/perflog`, `tools/regime`,
`tools/sector` and `tools/dailyreview`, it carries no `SKILL.md` and isn't part
of the plugin manifest, so it stays out of the `test_repo.py` identity checks.

```bash
python3 tools/autopilot/autopilot.py run RELIANCE --config trader-in/config.json --write
python3 tools/autopilot/autopilot.py scan --config trader-in/config.json --top 5
```

## What it automates, and what it refuses to

It is the same five commands you would type by hand - india-entry, india-exit,
india-timemachine, india-budget, india-risk - run as subprocesses, plus the
loop and the arithmetic a person doesn't have time to do for every candidate:

1. **Entry** - `india-entry/entry.py check SYMBOL`. If the setup hasn't
   triggered, autopilot stops there and says so (`waiting` / `expired`).
2. **Stop & target** - every combination of `--stops` (default
   `or-low,or-mid,atr:1.5,atr:2.0`) and `--targets` (default `1.5R,2R,3R`) is
   planned with `india-exit/exit.py`. The ATR stops are not favored over the
   opening-range ones: a tighter stop can get stopped out by ordinary noise
   more often than a wider one clears, so step 4 below only picks whichever
   combo the simulation actually says is best, ATR included or not.
3. **Probability** - each planned combo is replayed 10,000 times with
   `india-timemachine/timemachine.py run`: probability of reaching the target,
   probability of hitting the stop, and the net-of-charges expected R
   (`avg_R_net`) - the same number a disciplined trader would optimize for by
   hand, just compared across more combos than anyone checks manually.
4. **Pick one** - the combo with the highest `avg_R_net`, but only among
   combos that clear three floors: the config's own `min_reward_risk`,
   `--min-win-prob` (probability of finishing green, default 0), and
   `--min-ev` (minimum simulated net R, default 0 - **a negative-expectancy
   setup is never called READY**, even if every other gate passes).
5. **Size** - `india-budget/size.py` sizes the winning combo to the config's
   budget and max loss, charges included.
6. **Risk-check** - `india-risk/check.py` runs every existing gate (duplicate
   orders, daily loss, sector concentration, the consecutive-loss breaker) on
   the sized order.

What comes out is one of:

- **READY** - sized, risk-checked, and the winning combo cleared your
  probability/expectancy floors. A real candidate.
- **MARGINAL** - triggered, sized and passed risk/budget, but no combo tried
  cleared your floors. Shown so you can see what was passed over and why, not
  something to take.
- **BLOCKED** - india-risk refused it (with the reasons); nothing was sized
  further.
- **waiting / expired / refused / no_plan** - the chain stopped earlier,
  with the reason from whichever stage stopped it.

**It never calls india-broker.** Every run ends at a sized, risk-checked
ticket and the same line: review it with `india-broker/ticket.py show`, then
approve it yourself with an explicit yes - the one gate this pack never
automates for anyone.

## `scan`

Runs `india-scanner/scan.py orb` for the day's breakout candidates, then the
full chain above on each hit, and prints the READY ones first (best expected
R first), then the MARGINAL ones underneath so you can see what else fired
and why it didn't make the cut. `--top N` keeps only the N best READY results.

On a real morning this is usually a short list: of 21 real breakouts on one
test day, only one cleared the default expectancy floor - the other 20 had
technically triggered the setup but, once you price in a realistic chance of
actually reaching the target before the stop, several had a *negative*
expected return even after passing every risk and budget check.

## Why this and not a bigger change to the skills themselves

Every stage is the real skill's own script, called exactly as you'd call it
yourself - no trading logic is duplicated here, only the loop over stop/target
combos and the comparison between them. If a stage errors (bad config, the
network down, a refusal), that symbol is skipped with the reason shown; one
bad symbol never stops the rest of a `scan`.

Tests: `tests/test_autopilot.py` (the ranking rule is tested directly, with
no subprocess; the full chain is tested offline against the same RELIANCE
fixture india-entry and india-timemachine already use).

Education and tooling, not financial advice.
