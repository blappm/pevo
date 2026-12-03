"""Tarifdaten, die checkdateformat() nicht lesen kann, dürfen den Lauf nicht
abbrechen.  Der Code behandelt einen Zeitstempel 0 bereits als "keine
Grenze" (Prüfungen auf > 0); ein unlesbares Datum führt nun genau dorthin.
"""
from datetime import datetime

import pytest
import yaml

from conftest import lo


def _tarifs(start, end, timerange="00:00-24:00"):
    return yaml.safe_load(f"""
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


def _profiles(tarifs):
    cfg = {"tarifs": {"grid_name_key": "", "import_name_key": "", "export_name_key": "T1"}}
    return lo.calculate_48h_profiles(tarifs, cfg, datetime(2026, 12, 5, 8), False)


def test_valid_dates_give_price():
    _, sell = _profiles(_tarifs("01.01", "31.12"))
    assert sell[0] == pytest.approx(0.12)


@pytest.mark.parametrize("start,end", [("2026-01-01", "31.12"), ("01.01", "Ende"), ("", "")])
def test_unreadable_tariff_dates_mean_no_limit(start, end):
    _, sell = _profiles(_tarifs(start, end))
    assert sell[0] == pytest.approx(0.12)


def test_unreadable_time_range_end_means_open_end():
    _, sell = _profiles(_tarifs("01.01", "31.12", timerange="00:00-xx"))
    assert sell[10] == pytest.approx(0.12)
