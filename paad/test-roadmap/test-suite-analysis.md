# Test suite analysis -- linopt-battery

Date: 2026-12-03, `main` at 0fed0d3.

## What exists

- One program: `src/linopt-battery/linopt-battery.py` (1750 lines, Python,
  scipy MILP solver, pyyaml, rrdtool). No dependency file, no test setup.
- **No tests on `main`.** Grading was therefore skipped. Open PRs #1-#11 add a
  pytest harness and one regression test per fix; they are not on `main` and
  were not graded. When they merge, grade them before Phases 7-11 run.
- No coverage tool in the repo; gaps were found by reading the source.
- No test-data mechanism; scenarios are small enough to build inline (lists of
  prices, PV and load per step; small tariff YAML dicts).
- `rrdtool` needs the librrd system library, which development machines usually lack, so every
  tier needs a stand-in for it.

## Untested behaviour, by area

| Area | Lines (main) | Touched by open PR | Phase |
|---|---|---|---|
| Tariff price lookup | 39-86 | #11 (date handling only) | 1, 11 |
| 72 h profiles, daily min/max | 87-115, 1058-1081 | -- | 2 |
| RRD readers | 117-226 | -- | 3 |
| Flex scheduling | 859-908 | -- | 4 |
| CLI checks, missing-price fallback | 1136-1308 | -- | 5 |
| Optimiser constraints & post-processing | 227-1049 | #2-#7, #9 (parts) | 6, 7, 8 |
| Mode selection | 1368-1520 | #8 (yesterday window) | 9 |
| CLI forecasts, profile rotation | 1310-1362 | #8, #10 | 10 |
| Date parsing | 25-38 | #11 | 11 |

Not planned: the human-readable table's chart-JSON file
(`/opt/rrd/tmp/ems_linopt_data.json`, hard-coded path -- can't be pointed at a
test folder without changing the program), and the debug printouts
(`--debugprice/-solver/-matrix/-opmode`), which only print.

## Test stand-ins and test data (the ledger)

Every stand-in is classed as one of:
- **boundary** -- replaces a real outside system (files on disk written by
  other services, the clock); permanent and correct.
- **scaffold** -- exists only because the code is hard to test as written;
  it marks test debt and names the code change that would make it
  unnecessary (that change is not made by this roadmap).
- **data** -- constructed test inputs that are permanent and correct.

| Stand-in | Class | Phases | Retired by |
|---|---|---|---|
| Empty `rrdtool` module put into `sys.modules` before loading the script | scaffold | all unit/integration | importing `rrdtool` inside the two RRD functions instead of at the top of the script |
| `rrdtool_stub/rrdtool.py` first on `PYTHONPATH` for subprocess runs | scaffold | 5, 9, 10 | same |
| Fake `rrdtool.fetch` / `rrdtool.lastupdate` returning chosen rows | boundary | 3 | -- (RRD files are written by other PEVO services) |
| Redirecting `glob.glob` / `os.path.exists` away from `/opt/rrd/pred/` and `/opt/rrd/bat/` | scaffold | 3 | passing the RRD folders as parameters |
| Clock (`datetime.now()` in the forecast reader) | boundary | 3 | -- (fake fetch echoes the requested start, so no clock patching needed) |
| `syslog` (recording stand-in, autouse in the unit conftest) | boundary | 3 | -- (keeps made-up errors out of the host journal; the e2e human-readable run, skipped on live systems, still logs) |
| Tariff YAML snippets / dicts | data | 1, 2, 5, 9, 10, 11 | -- |
| Price, PV, load arrays | data | 4-10 | -- |
| Skip when `/opt/rrd/tmp` exists | scaffold | 5 | making the chart-JSON output path an option |
