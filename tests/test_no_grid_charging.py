"""Netzladeverbot (6c): Die Batterie darf nur aus PV-Überschuss laden.

Für AC-gekoppelte Batterien zieht das Laden Laden/eff am AC-Knoten.  Die
Grenze muss diesen AC-Bezug begrenzen, nicht die Batterieseite -- sonst
wird die Differenz aus dem Netz nachgekauft.
"""
import pytest

from conftest import run

N = 48
EFF = 0.9


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_charging_draws_no_grid_power(battype):
    pv = [0.0] * N
    # Nur zwei Sonnenstunden: Der Akku wird aus PV allein nicht voll.
    for t in (10, 11):
        pv[t] = 4.5
    # Negativer Verkaufspreis macht Laden im Eigenverbrauch attraktiv,
    # Netzbezug ist billiger als der vermiedene Verkaufsverlust.
    schedule = run(
        battype=battype, eff=EFF,
        current_soc_pct=0.0,
        pv_forecast_profile=pv,
        buy_profile=[0.10] * N,
        sell_profile=[-0.20] * N,
    )
    for e in schedule:
        charge_ac = e["charge_kw"] if battype == "DC" else e["charge_kw"] / EFF
        # grid_buy_kw wird bei Preisen <= 0 in der Anzeige auf 0 gesetzt (10d),
        # daher prüfen wir die physikalische Grenze direkt.
        if e["charge_kw"] > 0:
            assert charge_ac <= e["pv_kw"] - e["load_kw"] + 0.02, e
