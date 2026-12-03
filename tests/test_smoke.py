"""Grundtest: Der Optimierer läuft und liefert einen plausiblen 48h-Plan."""
import pytest

from conftest import run


def test_plan_has_48_steps_and_uses_battery_for_load():
    N = 48
    schedule = run(
        consumption_profile=[1.0] * N,
        buy_profile=[0.30] * N,
        sell_profile=[0.05] * N,
    )
    assert len(schedule) == N
    # Teurer Netzbezug: Die ganze nutzbare Ladung (50 % von 10 kWh) wird
    # für den Eigenverbrauch entladen.
    assert sum(e["discharge_kw"] for e in schedule) == pytest.approx(5.0, abs=0.05)
    assert schedule[-1]["soc_kwh"] == pytest.approx(0.0, abs=0.05)
