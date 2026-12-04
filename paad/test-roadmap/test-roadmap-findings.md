# Findings -- linopt-battery

Bugs noticed while planning and writing the tests. They are not fixed by the test roadmap;
the test that pins each one goes red when it is fixed -- update that test then.

## F1 -- An unreadable tariff date stops the price lookup

**Where:** src/linopt-battery/linopt-battery.py:38, :46, :47, :67, :69

**Behavior:** `checkdateformat("31.02", "00:00", 2026)` returns `0`; a tariff
list with `start: bogus` makes `get_aktueller_preis` raise
`AttributeError: 'int' object has no attribute 'timestamp'` (verified
2026-12-03).

**Contradicts:** the guards `startdateutime > 0` / `enddateutime > 0` (:49)
and `starttimeutime > 0` (:68), which expect an unreadable date to come
through as 0 and be skipped.

**Action:** decide whether an unreadable date is skipped or fatal, and
reconcile :38 with :46-:49. PR #11 proposes a fix.

**Pinned by:** Phase 11 --
`tests/unit/test_tariff_date_formats.py::test_unreadable_season_date_stops_the_lookup_with_attributeerror`
and `::test_unreadable_time_range_stops_the_lookup_with_attributeerror`
go red when this is fixed; so do `::test_unreadable_date_or_time_returns_0`
and `::test_none_date_returns_0`, because PR #11 makes `checkdateformat`
return None instead of 0.

## F2 -- `--sell-forecast` values are read as two different days

**Where:** src/linopt-battery/linopt-battery.py:1311 vs :1322-:1335

**Behavior:** with a 72-value `--sell-forecast` of 0.01 (x24), 0.02 (x24),
0.03 (x24) and `--date 01.06.2026:01:00`, the plan's step 0 (today 01:00)
has `sell_p` 0.01, while the threshold logic takes 0.01 as yesterday's prices
and 0.02 as today's (verified 2026-12-03).

**Contradicts:** the comment at :1322 ("Gestern: Die ersten 24 Stunden") and
the slice at :1311, which treats index 0 as today midnight, like the comment
at :1291.

**Action:** decide which day the first 24 values are, and make :1311 and
:1322-:1335 agree. PR #8 proposes a fix.

**Pinned by:** Phase 10.

## F3 -- `--is-holiday` is not used for the daily min/max export price

**Where:** src/linopt-battery/linopt-battery.py:1232, :1235, :1339, :1342

**Behavior:** the price profile is built with `args.is_holiday` (:1235), but
yesterday's and today's min/max export prices are always looked up with
`ist_feiertag=False` (:1232, passed at :1339 and :1342).

**Contradicts:** the `--is-holiday` option itself, which reaches only one of
the two lookups of the same export tariff.

**Action:** decide whether the holiday flag should apply to the min/max scan
too, and make :1235 and :1339/:1342 agree. No open PR addresses this.

**Pinned by:** Phase 9.

## F4 -- The day-2 charge target is computed but not enforced

**Where:** src/linopt-battery/linopt-battery.py:762, :769

**Behavior:** `effektives_ziel_morgen` is computed (:762) but the constraint
added for day 2 uses a right-hand side of `0.0` (:769), so it only requires
day 2 not to lose charge, not to reach the target.

**Contradicts:** the day-1 constraint built the same way, which uses
`current_soc_kwh - effektives_ziel_heute` (:735), and the comment at :747
("Das gleiche kaufmaennische Filtergitter fuer morgen anwenden").

**Action:** decide whether day 2 should be held to its target and reconcile
:769 with :735. PR #9 proposes a fix.

**Pinned by:** Phase 7.

## F5 -- A night tariff over midnight costs 0.0 between 00:00 and the end

**Where:** src/linopt-battery/linopt-battery.py:67-71

**Behavior:** with a grid tariff `22:00-06:00` (night) and `06:00-22:00`
(day), the price at 23:00 is the night price, but at 03:00 it is 0.0 -- no
range matches. Pinned by
`tests/unit/test_tariff_price.py::test_overnight_range_covers_the_evening_but_not_the_early_morning`.

**Contradicts:** line 70 extends a range whose end is before its start to
the next day (so `22:00-06:00` is meant to run until 06:00), but line 67
always anchors the start at 22:00 of the queried day, so the 00:00-06:00
part of the previous evening's range is never found.

**Action:** decide whether `22:00-06:00` should cover 00:00-06:00 too, and
reconcile line 67 with line 70. Until then, tariffs must be written as two
ranges (`00:00-06:00`, `22:00-24:00`) to be priced correctly.

**Pinned by:** Phase 1 -- the 03:00 assertion goes red when this is fixed.

## F6 -- A season crossing New Year is not applied from January to March

**Where:** src/linopt-battery/linopt-battery.py:46-49

**Behavior:** a tariff list with `start: 01.10`, `end: 31.03` is priced in
November, but on 14.01.2026 and 31.03.2026 it does not match and the price
is 0.0. Pinned by
`tests/unit/test_tariff_price.py::test_season_crossing_new_year_does_not_apply_in_january_to_march`.

**Contradicts:** line 48 moves the end date into the next year when it lies
before the start (so the season is meant to run 01.10 to 31.03), but the
start is always taken in the queried year, so January to March of that year
are before the start (line 49) and skipped.

**Action:** decide whether such a season should cover January to March, and
reconcile lines 46-48 with line 49.

**Pinned by:** Phase 1 -- the January/March assertions go red when this is
fixed.

## F7 -- An afternoon run switches only tomorrow morning to self-consumption

**Where:** src/linopt-battery/linopt-battery.py:1480-1482, :1499-1505

**Behavior:** with export prices 0.05/0.30 today and a flat 0.08 tomorrow,
an 08:00 run plans all of tomorrow and the next morning as self-consumption,
but a 14:00 run plans only tomorrow 00-11 that way; tomorrow 12-23 and the
following morning stay in market mode (verified 2026-12-03). Pinned by
`tests/e2e/test_mode_selection.py::test_afternoon_run_with_a_flat_tomorrow_switches_only_tomorrow_morning`.

**Contradicts:** the comment at :1480 ("Reicht die Grundmarge fuer Morgen
nicht, sperren wir BEIDE Haelften (Morgen und Abend)!"), while :1482 sets
only `selfc_tomorrow_morning`; and the comment at :1500 ("Default-Fallback
gekoppelt an Morgen Vormittag"), which the morning branch implements at
:1437 but the afternoon branch does only when tomorrow's prices are missing.

**Action:** decide whether a flat tomorrow should lock both halves and the
following morning in an afternoon run too, and make :1481-:1482 and
:1499-:1505 agree with :1417-:1419 and :1437. No open PR addresses this.

**Pinned by:** Phase 9.

## F8 -- Yesterday's evening price is read from today's tariff prices

**Where:** src/linopt-battery/linopt-battery.py:1388-1389, :1448-1449

**Behavior:** with export prices from the tariff YAML, a flat 0.08 today
and 0.05/0.30 on every other day, an 08:00 run plans this morning (today
08-11) and this afternoon as self-consumption -- yesterday's 0.30 evening
price would have made this morning market (verified 2026-12-04). Pinned by
`tests/e2e/test_mode_selection.py::test_a_flat_today_switches_today_to_self_consumption`.

**Contradicts:** the names `past_24h_window` and
`max_sell_price_evening_yesterday`: the window is steps 0..23 of
`full_sell_source`, which starts at today midnight (comment at :1291), so
"yesterday" is today. F2 is the same mix-up for `--sell-forecast`; this is
the tariff-YAML path.

**Action:** decide where yesterday's prices come from on the tariff path
and read them from there. PR #8 changes this window.

**Pinned by:** Phase 9.
