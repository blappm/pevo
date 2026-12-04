"""Forecasts given on the command line -- roadmap Phase 10.

Runs linopt-battery.py as a separate process.  Unlike the shared ``run``
fixture, the runner here can leave out --pv-forecast or --consumption, so
that profile comes from RRD -- with the rrdtool stand-in, all zeros.

Current behaviour is pinned; PR #8 (``--sell-forecast`` days, finding F2)
and PR #10 (shifting PV/consumption to the start hour) change it.
"""
import json
import os
import subprocess
import sys

import pytest
import yaml

from e2e_support import SCRIPT, STUB, Run, tariffs

RISING = [float(i) for i in range(48)]       # value = index, easy to trace


@pytest.fixture
def run_cli(tmp_path):
    def _run(*args, pv=None, load=None, steps=48):
        yaml_path = tmp_path / "tarifs.yaml"
        yaml_path.write_text(yaml.safe_dump(tariffs()))
        cmd = [sys.executable, str(SCRIPT), "--tarifs-yaml", str(yaml_path),
               "-c", "10", "--max-charge", "5", "--max-discharge", "5",
               "--current-soc", "50", "--json-output", *args]
        if pv is not None:
            cmd += ["--pv-forecast", json.dumps(pv)]
        if load is not None:
            cmd += ["--consumption", json.dumps(load)]
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(STUB)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        return Run(subprocess.run(cmd, capture_output=True, text=True, env=env,
                                  cwd=tmp_path, timeout=300))
    return _run


def pv(plan):
    return [e["pv_kw"] for e in plan]


def load(plan):
    return [e["load_kw"] for e in plan]


# --- PV and consumption: shifted to the start hour or not --------------------
# A 14:00 run starts at step 14 of the day.

SHIFTED = RISING[14:] + RISING[:14]


def test_both_given_on_the_command_line_are_used_from_step_0(run_cli):
    r = run_cli("--date", "14.01.2026:14:00", pv=RISING, load=RISING)
    assert pv(r.plan) == RISING
    assert load(r.plan) == RISING


def test_only_pv_given_is_shifted_to_the_start_hour(run_cli):
    # PR #10 stops shifting a command-line profile; then pv == RISING.
    r = run_cli("--date", "14.01.2026:14:00", pv=RISING)
    assert pv(r.plan) == SHIFTED
    assert load(r.plan) == [0.0] * 48          # from RRD: nothing there


def test_only_consumption_given_is_shifted_to_the_start_hour(run_cli):
    # PR #10 stops shifting a command-line profile; then load == RISING.
    r = run_cli("--date", "14.01.2026:14:00", load=RISING)
    assert load(r.plan) == SHIFTED
    assert pv(r.plan) == [0.0] * 48


def test_shift_wraps_around_to_the_first_values(run_cli):
    r = run_cli("--date", "14.01.2026:14:00", pv=RISING)
    # step 33 is the last of the 48 values; step 34 starts over at value 0
    assert pv(r.plan)[33:36] == [47.0, 0.0, 1.0]


def test_midnight_run_is_not_shifted_either_way(run_cli):
    r = run_cli("--date", "14.01.2026:00:00", pv=RISING)
    assert pv(r.plan) == RISING


def test_quarter_hour_run_shifts_by_quarter_hours(run_cli):
    rising = [float(i) for i in range(192)]
    r = run_cli("-r", "15", "--date", "14.01.2026:10:37", pv=rising)
    # 10:30 is quarter-hour step 42
    assert pv(r.plan)[:2] == [42.0, 43.0]
    assert pv(r.plan)[-1] == 41.0


# --- --sell-forecast: which day is which -------------------------------------
# 72 values, one block of 24 per day.  Each block has its lowest price in
# its first hour and its highest in its last, so a block boundary off by
# one hour shows in the min/max:  0.011 / 0.015 ... / 0.019,  0.021 / 0.025
# ... / 0.029,  0.031 / 0.035 ... / 0.039.  --date 01.06.2026:01:00.


def day_block(k):
    return [round(0.01 * k + 0.001, 3)] + [round(0.01 * k + 0.005, 3)] * 22 \
        + [round(0.01 * k + 0.009, 3)]


DAYS = day_block(1) + day_block(2) + day_block(3)
ZERO = [0.0] * 48


def opmode_line(out, name):
    return next(line for line in out.splitlines() if line.strip().startswith(name))


def test_sell_forecast_starts_the_plan_at_today_midnight(run_cli):
    r = run_cli("--date", "01.06.2026:01:00", "--sell-forecast", json.dumps(DAYS),
                pv=ZERO, load=ZERO)
    sell = [e["sell_p"] for e in r.plan]
    assert sell[0] == pytest.approx(0.015)      # today 01:00 = value 1
    assert sell[22] == pytest.approx(0.019)     # today 23:00 = value 23
    assert sell[23] == pytest.approx(0.021)     # tomorrow 00:00 = value 24
    assert sell[47] == pytest.approx(0.031)     # day after 00:00 = value 48


def test_sell_forecast_min_max_read_the_first_24_values_as_yesterday(run_cli):
    # F2, pinned as is: the plan uses the first block for today, the min/max
    # use it for yesterday.  PR #8 makes it today and the second tomorrow.
    r = run_cli("--date", "01.06.2026:01:00", "-O", "--sell-forecast", json.dumps(DAYS),
                pv=ZERO, load=ZERO)
    assert "INFO: Test-Modus aktiv. Min/Max-Preise für Gestern, Heute und Morgen " \
           "direkt aus 72-Array extrahiert." in r.out
    assert "[Gestern: Min=0.011, Max=0.019]" in opmode_line(r.out, "selfc_yesterday_evening")
    assert "[Heute:   Min=0.021, Max=0.029]" in opmode_line(r.out, "selfc_today_evening")
    assert "[Morgen:  Min=0.031, Max=0.039]" in opmode_line(r.out, "selfc_tomorrow_morning")


def modes(plan):
    return "".join("M" if e["debug_mode"].startswith("FALL 1") else "S" for e in plan)


def test_sell_forecast_day_mixup_decides_todays_mode(run_cli):
    # F2, pinned as is: the plan shows today at 0.05 / 0.30 (worth trading),
    # but the mode for this afternoon is decided on the flat second day.
    spread_day = [0.05] * 12 + [0.30] * 12
    forecast = spread_day + [0.08] * 48
    r = run_cli("--date", "14.01.2026:08:00", "--sell-forecast", json.dumps(forecast),
                pv=ZERO, load=ZERO)
    assert [e["sell_p"] for e in r.plan][4] == pytest.approx(0.30)   # today 12:00
    assert modes(r.plan) == "M" * 4 + "S" * 44


def test_sell_forecast_of_the_wrong_length_stops_the_run(run_cli):
    r = run_cli("--date", "01.06.2026:01:00", "--sell-forecast", json.dumps(DAYS[:71]),
                pv=ZERO, load=ZERO)
    assert r.code != 0
    assert "Das --sell-forecast Array muss im 60m-Modus exakt 72 Werte enthalten!" in r.err
    assert "[{" not in r.out
