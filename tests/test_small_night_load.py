"""Kleine Nachtlasten unter min_discharge_trigger bleiben in der Bilanz.

Der Trigger soll nur verhindern, dass die Batterie für Kleinstlasten
entlädt.  Wird die Last für den Solver auf 0 gesetzt, plant er Export,
als gäbe es keinen Hausverbrauch -- der echte Export ist kleiner.
"""
import pytest

from conftest import market_mode, run

N = 48
EFF = 0.95


def _night_export():
    sell = [0.0] * N
    sell[20] = 0.50
    return run(**market_mode(
        eff=EFF,
        current_soc_pct=100.0,
        consumption_profile=[0.3] * N,
        min_discharge_trigger=0.5,
        sell_profile=sell, buy_profile=[0.30] * N,
    ))


def test_planned_export_leaves_room_for_house_load():
    e = _night_export()[20]
    assert e["discharge_kw"] > 0
    # AC-Knoten: PV + eff*Entladen + Netzkauf = Verbrauch + Netzverkauf
    supply = e["pv_kw"] + EFF * e["discharge_kw"] + e["grid_buy_kw"]
    demand = e["load_kw"] + e["grid_sell_kw"]
    assert supply == pytest.approx(demand, abs=0.02), e


def test_small_load_alone_does_not_trigger_discharge():
    schedule = _night_export()
    # Ausser im lukrativen Verkaufsschritt t=20 wird die 0.3-kW-Last
    # aus dem Netz gedeckt.
    for e in schedule:
        if e["step"] != 20:
            assert e["discharge_kw"] == 0, e
