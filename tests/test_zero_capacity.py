"""Anlagen ohne Batterie (-c 0) müssen einen Plan liefern."""
from conftest import run

N = 48


def test_zero_capacity_returns_schedule_without_battery_use():
    pv = [0.0] * N
    for t in range(10, 15):
        pv[t] = 3.0
    schedule = run(
        capacity_kwh=0.0,
        pv_forecast_profile=pv,
        consumption_profile=[1.0] * N,
        buy_profile=[0.30] * N, sell_profile=[0.05] * N,
    )
    assert len(schedule) == N
    for e in schedule:
        assert e["charge_kw"] == 0 and e["discharge_kw"] == 0
        assert e["expected_soc_pct"] == 0.0
