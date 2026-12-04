# Test roadmap -- linopt-battery

Built 2026-12-03 against `main` at 0fed0d3, with 11 PRs open (#1 test harness,
#2-#11 bug fixes). Full analysis and the test-double ledger:
`paad/test-roadmap/test-suite-analysis.md`. Bugs found while planning:
`paad/test-roadmap/test-roadmap-findings.md`.

## Decisions

**Production code is never changed.** This roadmap only adds or edits tests.
A test that exposes a bug pins the current behaviour and the bug goes to the
findings log -- it is never fixed here. When the developer later fixes it, that
test fails, and that failure is the signal.

- **Runner:** pytest + pytest-cov (developer's choice). Test-only dependencies
  go in `tests/requirements-roadmap.txt` (scipy, numpy, pyyaml, pytest,
  pytest-cov); fold into `tests/requirements.txt` once PR #1 is merged.
- **Built against current `main`, not after the open PRs** (developer's
  choice). Tests pin today's behaviour; tests in Phases 7-11 are expected to go
  red when PRs #2-#11 merge -- update them then, that red is the signal.
- **Order:** areas no open PR touches first, then optimiser guarantees that
  hold before and after the fixes, then the areas PRs #2-#11 change
  (developer's choice). Before starting Phases 7-11, check which PRs have
  merged: for a merged PR, grade its regression test instead of duplicating it
  and pin the fixed behaviour.
- **Weak-test rewrite:** not applicable -- `main` has no tests.
- **Test organization (detected default):** Python, path-selected tiers:
  `tests/unit/`, `tests/integration/`, `tests/e2e/`. Each tier folder carries
  its own `conftest.py`; do **not** add `tests/conftest.py` or `pytest.ini`
  (PR #1 adds both -- avoid the collision). Test modules are imported
  under their bare file name (no `__init__.py`), so every test file name
  must be unique across all of `tests/`, including the files PRs #1-#11
  add (PR #11 adds `tests/test_tariff_dates.py`). Shared helpers go in a
  uniquely named module, never `from conftest import`. The script has a hyphen in its
  name, so tests load it with `importlib.util.spec_from_file_location`, and a
  stand-in `rrdtool` module is installed into `sys.modules` unless one has
  already been imported (same guard as PR #1). E2E tests run the script as a subprocess with
  a stand-in `rrdtool.py` directory first on `PYTHONPATH`.
- **Environment:** a venv with `tests/requirements-roadmap.txt`; on the office
  server it lives at `/scratch/zaucker/tmp/pevo-venv` (never in `$HOME`).
  Run with at most 4 workers.
- **Coverage for gap-finding:** no coverage tool existed in the repo; this plan
  was made by reading the source. Coverage is never evidence a test is good.
- **Throwaway copies** used to check each phase's tests against injected bugs
  (`$TMPDIR/paad-test-roadmap-<run-id>/phase-<N>`) may be removed with
  `git worktree remove --force` without asking (developer's OK, 2026-12-03).
  `tests/requirements-roadmap.txt` approved for commit (same date).
- **Every phase's definition of done** includes the recommendation to run
  `agentic-review` on the accumulated `test-roadmap` branch before merging it
  upstream (in a fresh session).

Tiers (run | coverage), from the repo root:
- unit:        `python -m pytest tests/unit`        | `python -m pytest --cov=src/linopt-battery --cov-report=term-missing tests/unit`
- integration: `python -m pytest tests/integration` | `python -m pytest --cov=src/linopt-battery --cov-report=term-missing tests/integration`
- e2e:         `python -m pytest tests/e2e`         | (none -- the script runs as a separate process; coverage not wired up)

Integration tests at 15-minute resolution are slow under coverage (about
80 s each, under 1 s without): the solver input is built in Python loops
and coverage tracing slows them. Expected, not a hang (noted 2026-12-03,
Phase 4).

## Phase 1: Tariff price lookup

Tier:     unit
Catches:  grid or import fees not added to the base price; the HKN premium
          added to a zero/negative export price, or missing from a positive
          one; the holiday tariff ignored on a holiday, or used when the
          tariff list says `holidaystarif: '-'`; an overnight time range
          (e.g. 22:00-06:00) no longer wrapping past midnight in the evening,
          or changing what the 00:00-06:00 part costs (today 0.0 -- F5);
          Saturday/Sunday entries not used on weekends; a season window
          crossing New Year (01.10-31.03) changing which months it covers
          (today Oct-Dec only -- F6); a tariff list other than the selected
          one being priced; an empty tariff list not returning 0.0.
Produces: tests/unit/conftest.py, tests/unit/test_tariff_price.py,
          tests/requirements-roadmap.txt
Branch:   test-roadmap
Landed:   2026-12-03 02cf480 (negate a condition, flip a comparison, alter a constant, off-by-one a boundary)

Note: well-formed dates only -- unreadable dates are Phase 11 (PR #11 area).
Findings pinned here: F5, F6 (`paad/test-roadmap/test-roadmap-findings.md`).

## Phase 2: 72-hour price profiles and daily min/max export price

Tier:     unit
Catches:  the buy price no longer being grid + import tariff; a profile not
          72 h long (72 steps at 60 min, 288 at 15 min); the tariff sampled at
          the start of a step instead of its middle, shifting a 06:00 tariff
          change by one step; the weekday/Saturday/Sunday switch not happening
          at midnight inside the 72 h window; the holiday flag not reaching
          the lookup; the daily min/max export scan covering the wrong day or
          the wrong number of steps.
Produces: tests/unit/test_price_profiles.py
Branch:   test-roadmap
Landed:   2026-12-03 a67f413 (alter a constant, off-by-one a boundary, negate a condition)

Note: the profile samples the tariff at mid-step, the min/max scan at the
start of each step; both are pinned as they are.

## Phase 3: RRD forecast and battery-level readers

Tier:     unit
Catches:  PV from several MPPT prediction files summed or averaged wrongly
          per time bucket; `.tmp` prediction files being read; the fallback to
          `predictions_cons.rrd.tmp` lost; consumption not reduced by the
          flex-history power only when the wallbox-mode value is above 0.5;
          a deduction driving consumption below 0 not clamped to 0; an hourly
          RRD row not spread over the four 15-minute buckets it covers; the
          live battery level not falling back to the third data source, or
          not returning nothing when no battery RRD exists or reading fails.
Produces: tests/unit/test_rrd_readers.py
Branch:   test-roadmap
Landed:   2026-12-03 7a03ea9 (alter a constant, negate a condition, flip a comparison, off-by-one a boundary)

Note: an hour where one MPPT has no value is filled by scaling up the
others (the total is divided by the average rows per MPPT); pinned as is.

## Phase 4: Flex-device scheduling

Tier:     integration
Catches:  a fixed number of flex hours placed in slots that are not the
          cheapest; slots above `flex_price_threshold` chosen; hours already
          run today not deducted from day 1 only; the `flex_hours = -1` mode
          giving more than the PV surplus left after battery charging (AC
          battery: charge counted as charge/eff); at 15-minute resolution,
          hours not turned into 4 slots per hour; the fallback that ignores
          the price threshold when too few cheap slots exist not kicking in.
Produces: tests/integration/conftest.py, tests/integration/test_flex_schedule.py
Branch:   test-roadmap
Landed:   2026-12-03 f73376c (off-by-one a boundary, alter a constant, negate a condition, flip a comparison)

## Phase 5: Command-line input checks and missing tomorrow prices

Tier:     e2e
Catches:  an efficiency outside 1-100 not reset to 95; min SoC above max SoC
          not swapped; a current SoC above max (or below min) not clamped to
          it; PV or consumption arrays of the wrong length not rejected with
          the "Fehler: Im 60m-Modus muessen exakt 48 Werte" message and no
          plan; a wrong-length `--buy-forecast` not stopping the run;
          `--date` with 15-minute resolution not starting at the right
          quarter-hour; before `--pdeliveryhour` with no prices for tomorrow,
          today's prices not copied to tomorrow; after it, tomorrow's sell
          price not shown as "-" with zero cashflow, or the human-readable
          table crashing on the "-" price.
Produces: tests/e2e/conftest.py, tests/e2e/e2e_support.py,
          tests/e2e/rrdtool_stub/rrdtool.py, tests/e2e/test_cli_inputs.py
Branch:   test-roadmap
Landed:   2026-12-03 be3f34f (negate a condition, flip a comparison, off-by-one a boundary)

Note: the human-readable run writes `/opt/rrd/tmp/ems_linopt_data.json`
(hard-coded). Tests that run without `--json-output` must skip when
`/opt/rrd/tmp` exists, so they can never overwrite a live chart file.
Use tariff-YAML prices here, not `--sell-forecast` (PR #8 area).

## Phase 6: Optimiser guarantees that survive the open fixes

Tier:     integration
Catches:  battery level leaving the min/max SoC band (DC battery); charging
          and discharging in the same step; self-consumption mode selling
          more than the PV surplus; a step with negative sell price (incl.
          market premium) still showing a grid sale, or not showing the
          surplus as curtailment; grid purchase exceeding `peak_shaving_kw`;
          at 15-minute resolution, not 192 steps or the SoC moving by a full
          hour's energy per step; an unsolvable setup not returning an empty
          plan.
Produces: tests/integration/test_optimizer_guarantees.py
Branch:   test-roadmap
Landed:   2026-12-03 f9d10b1 (off-by-one a boundary, alter a constant, negate a condition)

Note: DC battery and self-consumption scenarios only; AC and market-mode
export limits change with PRs #2-#5 and belong to Phases 7-8. The
charge/discharge either-or rule only shows in market mode with a
near-lossless battery (eff 0.99-1.0); the peak-shaving limit is set twice
in the solver input, so breaking only one copy changes nothing.

## Phase 7: Optimiser market-mode limits and charge targets

Tier:     integration
Catches:  (current behaviour pinned) the market-mode grid-sale limit not
          counting charging and curtailment (PR #2); the market-mode day
          boundary counted from index 0 instead of the start time (PR #5);
          small night loads under `min_discharge_trigger` dropping out of the
          energy balance (PR #6); the day-2 charge target not being enforced
          (PR #9) -- 1 finding, F4.
Produces: tests/integration/test_market_and_targets.py
Branch:   test-roadmap
Landed:   2026-12-03 815668c (alter a constant, off-by-one a boundary, flip a comparison)

Note: check PRs #2, #5, #6, #9 first -- if merged, grade their regression
tests and pin the fixed behaviour instead. (Checked 2026-12-03: all four
still open, current behaviour pinned.) PR #2's curtailment half is not
pinned: curtailing costs the solver money and buying it back earns nothing,
so no scenario makes the missing curtailment term change a plan.
Findings pinned here: F4.

## Phase 8: AC battery and installations without a battery

Tier:     integration
Catches:  (current behaviour pinned) the AC battery's discharge loss counted
          twice in the SoC (PR #3); an AC battery drawing more than the PV
          surplus at the grid connection while charging (PR #4); capacity 0
          crashing instead of producing a plan (PR #7).
Produces: tests/integration/test_ac_and_no_battery.py
Branch:   test-roadmap
Landed:   2026-12-03 7552f48 (alter a constant, flip a comparison)

Note: check PRs #3, #4, #7 first, as in Phase 7. (Checked 2026-12-03: all
three still open, current behaviour pinned.) The injected bug for capacity 0
(charge allowed at capacity 0) changes nothing visible -- the 0 kWh level
limit already forces charging to 0, verified identical plan -- so the
crash test was checked by reading, not by an injected bug (developer's OK,
2026-12-03). The zero-or-negative export price case was added after the
first injected bug (blanking only below 0) slipped through.

## Phase 9: Market vs self-consumption mode selection

Tier:     e2e
Catches:  a day whose export-price spread does not cover losses plus
          amortisation not switching to self-consumption; `--selfconsumption-only`
          not forcing every step to self-consumption ("FALL 2"); a morning run
          and an afternoon run mapping the day halves to the wrong blocks;
          missing tomorrow prices after the delivery hour not forcing
          self-consumption for tomorrow; `--is-holiday` affecting the price
          profile but not the daily min/max export prices -- 3 findings, F3, F7,
          F8.
Produces: tests/e2e/test_mode_selection.py
Branch:   test-roadmap
Landed:   2026-12-03 45ccc5f (flip a comparison, negate a condition, drop a state transition)

Note: PR #8 changes yesterday's price window used here; check it first.
(Checked 2026-12-03: still open, current behaviour pinned -- a flat today
makes this morning self-consumption via yesterday's check reading today's
prices.) Modes are read from each step's `debug_mode` (FALL 1/FALL 2) in
the JSON plan; the holiday test also reads the `-O` min/max lines.
Findings pinned here: F3, F7 (an afternoon run with a flat tomorrow
switches only tomorrow morning to self-consumption), F8 (yesterday's
evening price read from today's prices).

## Phase 10: Forecasts given on the command line

Tier:     e2e
Catches:  (current behaviour pinned) `--sell-forecast` values assigned to
          different days by the plan and by the profit threshold -- 1 finding,
          F2 (PR #8); PV and consumption given on the command line shifted
          (or not) to the start hour depending on whether the other one came
          from RRD (PR #10).
Produces: tests/e2e/test_cli_forecasts.py
Branch:   test-roadmap
Landed:   2026-12-03 7adf7a1 (off-by-one a boundary, negate a condition)

Note: (Checked 2026-12-03: PRs #8 and #10 still open, current behaviour
pinned.) The `--sell-forecast` day tests first used one flat price per
day; an injected bug dropping the last hour of "today" slipped through, so
each day now has its own lowest price in its first hour and highest in its
last. Findings pinned here: F2.

## Phase 11: Unreadable tariff dates

Tier:     unit
Catches:  (current behaviour pinned) a tariff with an unreadable start or end
          date stopping the price lookup with AttributeError -- 1 finding, F1
          (PR #11); `24:00` no longer read as 23:59; the `dd/mm` date form or
          a date with its own year no longer accepted.
Produces: tests/unit/test_tariff_date_formats.py
Branch:   test-roadmap
Landed:   2026-12-03 2606fe2 (alter a constant)

Note: (Checked 2026-12-03: PR #11 still open, current behaviour pinned.)
Three injected bugs, one per behaviour, all "alter a constant": "24:00"
read as 23:58, the dd/mm form built with "." instead of "/", and an
unreadable date returning the epoch instead of 0. An unreadable time range
(e.g. `25:00-26:00`) stops the lookup the same way as an unreadable season
date. Findings pinned here: F1.
