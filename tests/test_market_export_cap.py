"""Marktmodus: Netzverkauf darf nie mehr sein, als PV und Batterie liefern.

Regression zu 0fed0d3: Die Export-Grenze (6h) berücksichtigte weder das
Laden der Batterie noch die PV-Abregelung.  Derselbe PV-Überschuss konnte
so geladen (oder abgeregelt) UND verkauft werden; die Lücke wurde aus dem
Netz gekauft -- faktisch Netzladung bzw. Netz-zu-Netz-Durchleitung.
"""
import pytest

from conftest import market_mode, run

N = 48


def _scenario(battype):
    pv = [0.0] * N
    for t in range(10, 15):
        pv[t] = 5.0
    # Verkaufspreis liegt über dem Einkaufspreis: Kaufen + Verkaufen im
    # selben Schritt wäre ein (unphysikalisches) Geschäft.
    return run(**market_mode(
        battype=battype,
        current_soc_pct=0.0,
        pv_forecast_profile=pv,
        buy_profile=[0.10] * N,
        sell_profile=[0.20] * N,
        charge_incentive_mode="early",
    ))


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_no_simultaneous_buy_and_sell(battype):
    for e in _scenario(battype):
        assert not (e["grid_buy_kw"] > 0.01 and e["grid_sell_kw"] > 0.01), e


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_sell_never_exceeds_physical_production(battype):
    eff = 0.95
    for e in _scenario(battype):
        charge_ac = e["charge_kw"] if battype == "DC" else e["charge_kw"] / eff
        produced = e["pv_kw"] - e["load_kw"] - charge_ac - e["curtailment_kw"] + e["discharge_kw"] * eff
        assert e["grid_sell_kw"] <= max(0.0, produced) + 0.02, e
