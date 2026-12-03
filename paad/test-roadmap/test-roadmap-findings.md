# Findings -- linopt-battery

Bugs noticed while planning tests. They are not fixed by the test roadmap;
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

**Pinned by:** Phase 11.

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
