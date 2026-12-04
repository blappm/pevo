"""Tariff dates and time ranges in tarifs.yaml.

An unreadable date (start/end of a tariff list) or time range stops the run
with exit status 1 and a message naming the place, like an unreadable number
(test_tariff_numbers.py).  An empty or missing start/end means "no limit".
"""
from datetime import datetime

import pytest
import yaml

from conftest import lo
from test_tariff_numbers import run_script


def _tarifs(start="01.01", end="31.12", timerange="00:00-24:00", drop=()):
    tarifs = yaml.safe_load(f"""
export:
  selectedtarif: T1
  tariflists:
    - name: T1
      start: "{start}"
      end: "{end}"
      tarifentries:
        all:
          costs: 0.12
          weekday: ["{timerange}"]
          saturday: ["{timerange}"]
          sunday: ["{timerange}"]
""")
    for key in drop:
        del tarifs["export"]["tariflists"][0][key]
    return tarifs


def _profiles(tarifs):
    cfg = {"tarifs": {"grid_name_key": "", "import_name_key": "", "export_name_key": "T1"}}
    return lo.calculate_48h_profiles(tarifs, cfg, datetime(2026, 12, 5, 8), False)


def test_valid_dates_give_price():
    _, sell = _profiles(_tarifs())
    assert sell[0] == pytest.approx(0.12)


@pytest.mark.parametrize("start,end", [("", ""), ("01.01", ""), ("", "31.12")])
def test_empty_dates_mean_no_limit(start, end):
    _, sell = _profiles(_tarifs(start, end))
    assert sell[0] == pytest.approx(0.12)


def test_missing_dates_mean_no_limit():
    _, sell = _profiles(_tarifs(drop=("start", "end")))
    assert sell[0] == pytest.approx(0.12)


@pytest.mark.parametrize("kwargs,value", [
    ({"start": "2026-01-01"}, "2026-01-01"),
    ({"end": "Ende"}, "Ende"),
    ({"timerange": "00:00-xx"}, "00:00-xx"),
    ({"timerange": "0800"}, "0800"),
])
def test_unreadable_date_or_time_raises(kwargs, value):
    with pytest.raises(lo.TarifFehler, match=value):
        _profiles(_tarifs(**kwargs))


@pytest.mark.parametrize("kwargs,value", [
    ({"start": "2026-01-01"}, "2026-01-01"),
    ({"timerange": "00:00-xx"}, "00:00-xx"),
])
def test_unreadable_date_or_time_stops_the_run(tmp_path, kwargs, value):
    r = run_script(tmp_path, _tarifs(**kwargs))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "tarifs.yaml" in r.stderr and value in r.stderr
    assert "Traceback" not in r.stderr
    assert "[{" not in r.stdout
