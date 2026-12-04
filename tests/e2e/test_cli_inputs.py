"""Command-line input checks and missing tomorrow prices -- roadmap Phase 5.

Runs linopt-battery.py as a separate process.  Prices come from a tariff
YAML (not --sell-forecast, which is the PR #8 area); PV and consumption
from --pv-forecast / --consumption.  14.01.2026 is a Wednesday in January.
"""
import json

import pytest

from e2e_support import category, entry, needs_no_live_chart_dir, tariffs

DAY = "14.01.2026"
SUNNY = [5.0] * 10 + [0.0] * 38     # 5 kW PV for the first 10 steps, no load


def soc_pct(plan):
    return [e["expected_soc_pct"] for e in plan]


# --- efficiency --------------------------------------------------------------
# Efficiency shows on discharge: to cover 1 kW of load the battery has to
# give 1 / efficiency kW.

def load_per_discharge(plan):
    e = next(e for e in plan if e["discharge_kw"] > 0)
    return e["load_kw"] / e["discharge_kw"]


def discharging_run(run, *args):
    return run(*args, "--current-soc", "80", "--date", f"{DAY}:18:00",
               "--json-output", load=[1.0] * 48)


@pytest.mark.parametrize("given", ["120", "0.5"])
def test_efficiency_outside_1_to_100_is_reset_to_95(run, given):
    r = discharging_run(run, "--efficiency", given)
    assert "WARNING: Ungültiger Wirkungsgrad. Verwende Default von 95%." in r.out
    assert load_per_discharge(r.plan) == pytest.approx(0.95, abs=0.01)


def test_valid_efficiency_is_used_as_given(run):
    r = discharging_run(run, "--efficiency", "80")
    assert "Wirkungsgrad" not in r.out
    assert load_per_discharge(r.plan) == pytest.approx(0.80, abs=0.01)


# --- state of charge ---------------------------------------------------------

def test_min_soc_above_max_soc_is_swapped(run):
    r = run("--min-soc", "90", "--max-soc", "60", "--current-soc", "75",
            "--date", f"{DAY}:08:00", "--json-output", pv=SUNNY)
    assert "WARNING: --min-soc (90.0%) ist grösser als --max-soc (60.0%)." in r.out
    assert "vertauscht" in r.out
    assert max(soc_pct(r.plan)) == pytest.approx(90.0)
    assert min(soc_pct(r.plan)) >= 60.0 - 0.01


def test_current_soc_above_max_is_clamped_to_max(run):
    r = run("--current-soc", "95", "--max-soc", "80", "--min-soc", "10",
            "--date", f"{DAY}:08:00", "--json-output")
    assert "Setze Start-SOC für den Solver auf 80.0%." in r.out
    assert soc_pct(r.plan)[0] == pytest.approx(80.0)
    assert max(soc_pct(r.plan)) <= 80.0 + 0.01


def test_current_soc_below_min_is_clamped_to_min(run):
    r = run("--current-soc", "5", "--min-soc", "25",
            "--date", f"{DAY}:08:00", "--json-output")
    assert "Setze Start-SOC für den Solver auf 25.0%." in r.out
    assert soc_pct(r.plan)[0] == pytest.approx(25.0)


def test_current_soc_inside_the_band_is_kept(run):
    r = run("--current-soc", "55", "--date", f"{DAY}:08:00", "--json-output")
    assert "Setze Start-SOC" not in r.out
    assert soc_pct(r.plan)[0] == pytest.approx(55.0)


# --- array lengths -----------------------------------------------------------

@pytest.mark.parametrize("pv_len, load_len", [(47, 48), (48, 24)])
def test_pv_or_consumption_of_the_wrong_length_gives_no_plan(run, pv_len, load_len):
    r = run("--current-soc", "50", "--date", f"{DAY}:08:00", "--json-output",
            pv=[0.0] * pv_len, load=[0.0] * load_len)
    assert (f"Fehler: Im 60m-Modus müssen exakt 48 Werte angegeben werden "
            f"(PV={pv_len}, Cons={load_len}).") in r.out
    assert "[{" not in r.out


def test_quarter_hour_mode_needs_192_values(run):
    r = run("-r", "15", "--current-soc", "50", "--date", f"{DAY}:08:00",
            "--json-output")
    assert "Fehler: Im 15m-Modus müssen exakt 192 Werte" in r.out
    assert "[{" not in r.out


def test_buy_forecast_of_the_wrong_length_stops_the_run(run):
    r = run("--buy-forecast", json.dumps([0.3] * 47), "--current-soc", "50",
            "--date", f"{DAY}:08:00", "--json-output")
    assert r.code != 0
    assert "Das --buy-forecast Array muss im 60m-Modus exakt 48 Werte enthalten!" in r.err
    assert "[{" not in r.out


def test_buy_forecast_of_the_right_length_is_used(run):
    buy = [0.30] * 8 + [0.45] + [0.30] * 39
    r = run("--buy-forecast", json.dumps(buy), "--current-soc", "50",
            "--date", f"{DAY}:08:00", "--json-output")
    assert r.plan[0]["buy_p"] == pytest.approx(0.45)
    assert r.plan[1]["buy_p"] == pytest.approx(0.30)


# --- start time --------------------------------------------------------------

QUARTER_GRID = category([entry("Q", "0.50", ["10:30-10:44"]), entry("G", "0.20")])


def test_quarter_hour_run_starts_at_the_quarter_hour_of_date(run):
    r = run("-r", "15", "--date", f"{DAY}:10:37", "--current-soc", "50",
            "--json-output", tariff_doc=tariffs(grid=QUARTER_GRID), steps=192)
    plan = r.plan
    assert len(plan) == 192
    assert plan[0]["buy_p"] == pytest.approx(0.60)    # 10:30 step: 0.50 + import 0.10
    assert plan[1]["buy_p"] == pytest.approx(0.30)    # 10:45 step
    assert plan[95]["buy_p"] == pytest.approx(0.30)   # next day 10:15
    assert plan[96]["buy_p"] == pytest.approx(0.60)   # next day 10:30


def test_hourly_run_starts_at_the_hour_of_date(run):
    grid = category([entry("H", "0.50", ["10:00-10:59"]), entry("G", "0.20")])
    r = run("--date", f"{DAY}:10:37", "--current-soc", "50", "--json-output",
            tariff_doc=tariffs(grid=grid))
    assert r.plan[0]["buy_p"] == pytest.approx(0.60)
    assert r.plan[1]["buy_p"] == pytest.approx(0.30)
    assert r.plan[24]["buy_p"] == pytest.approx(0.60)


# --- no export prices for tomorrow -------------------------------------------

# The export tariff list ends today, so tomorrow (and the day after) has no
# export price.  Today the price is 0.05 at night and 0.12 from 12:00.
EXPORT_ENDS_TODAY = category(
    [entry("DAY", "0.12", ["12:00-24:00"]), entry("NIGHT", "0.05", ["00:00-11:59"])],
    start="01.01", end="14.01")


def test_before_delivery_hour_today_prices_are_copied_to_tomorrow(run):
    r = run("--date", f"{DAY}:10:00", "--current-soc", "50", "--json-output",
            tariff_doc=tariffs(export=EXPORT_ENDS_TODAY))
    assert "INFO: Morgen-Datei existiert noch nicht (vor 19 Uhr). Temporäre Spiegelung aktiv." in r.out
    plan = r.plan
    # step 0 is 10:00 today; step 14 is 00:00 tomorrow, step 26 12:00 tomorrow
    assert plan[0]["sell_p"] == pytest.approx(0.05)
    assert plan[2]["sell_p"] == pytest.approx(0.12)
    assert plan[14]["sell_p"] == pytest.approx(0.05)
    assert plan[26]["sell_p"] == pytest.approx(0.12)


def test_delivery_hour_is_configurable(run):
    r = run("--date", f"{DAY}:10:00", "--pdeliveryhour", "9", "--current-soc", "50",
            "--json-output", tariff_doc=tariffs(export=EXPORT_ENDS_TODAY))
    assert "WARNUNG: Es ist nach 9 Uhr und KEINE EPEX-Daten für morgen verfügbar!" in r.out


def test_after_delivery_hour_tomorrows_price_is_shown_as_dash(run):
    r = run("--date", f"{DAY}:20:00", "--current-soc", "50", "--json-output",
            pv=[5.0] * 48, tariff_doc=tariffs(export=EXPORT_ENDS_TODAY))
    assert "WARNUNG: Es ist nach 19 Uhr und KEINE EPEX-Daten für morgen verfügbar! " \
           "Schalte in den SelfUse-Schutzmodus." in r.out
    plan = r.plan
    today, tomorrow = plan[:4], plan[4:]
    assert [e["sell_p"] for e in today] == pytest.approx([0.12] * 4)
    assert all(e["sell_p"] == "-" for e in tomorrow)
    # without the dash rule, tomorrow's 0.0 price would rank at 100 %
    assert all(e["cashflow"] == 0.0 and e["prio_pct"] == 0 for e in tomorrow)


def test_prices_for_tomorrow_are_used_as_they_are(run):
    r = run("--date", f"{DAY}:20:00", "--current-soc", "50", "--json-output")
    assert "EPEX" not in r.out and "Spiegelung" not in r.out
    assert all(e["sell_p"] == pytest.approx(0.08) for e in r.plan)


@needs_no_live_chart_dir
def test_human_readable_table_handles_the_dash_price(run):
    r = run("--date", f"{DAY}:20:00", "--current-soc", "50", pv=[5.0] * 48,
            tariff_doc=tariffs(export=EXPORT_ENDS_TODAY))
    assert r.code == 0, r.err
    assert "Traceback" not in r.err
    assert "48h EMS-OPTIMIERUNGS-PLAN" in r.out
    assert "--- FOLGETAG" in r.out
    tomorrow_row = next(line for line in r.out.splitlines() if line.startswith("00:00 |"))
    assert tomorrow_row.split("|")[2].strip() == "-"
    assert "[EMS-DIAGNOSE-DEBUGGER]" in r.out
