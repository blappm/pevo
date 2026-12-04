"""Ladeziel (PART 7): Bis zur letzten Überschussstunde soll der Akku so voll
sein, wie es der ladbare PV-Überschuss erlaubt -- an Tag 1 wie an Tag 2.
"""
import pytest

from conftest import run

N = 48


def _soc_after_surplus(first, last):
    pv = [0.0] * N
    for t in range(first, last + 1):
        pv[t] = 5.0
    # Eigenverbrauch, aber kein Verbrauch im Horizont: Laden bringt dem
    # Solver nichts (es kostet den Verkaufspreis), nur das Ziel erzwingt es.
    schedule = run(
        current_soc_pct=10.0, min_soc_pct=10.0,
        pv_forecast_profile=pv,
        sell_profile=[0.20] * N, buy_profile=[0.30] * N,
    )
    return schedule[last]["soc_kwh"]


def test_day1_target_fills_battery():
    assert _soc_after_surplus(10, 14) == pytest.approx(10.0, abs=0.05)


def test_day2_target_fills_battery():
    assert _soc_after_surplus(34, 38) == pytest.approx(10.0, abs=0.05)
