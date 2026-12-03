"""AC-gekoppelte Batterie: Wirkungsgradverlust beim Entladen nur einmal.

Die Knotenbilanz liefert eff * Entladen an den AC-Knoten.  Der SoC darf
daher nur um Entladen sinken (wie bei DC), nicht um Entladen / eff --
sonst wird der Verlust doppelt verbucht (Round-Trip eff^3 statt eff^2).
"""
import pytest

from conftest import market_mode, run

N = 48
EFF = 0.9


def _discharge_all(battype):
    # Voller Akku, kein PV, abends ein hoher Verkaufspreis im Marktmodus.
    sell = [0.0] * N
    for t in range(18, 23):
        sell[t] = 0.50
    return run(**market_mode(
        battype=battype, eff=EFF,
        current_soc_pct=100.0, min_soc_pct=0.0,
        sell_profile=sell, buy_profile=[0.30] * N,
    ))


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_full_battery_content_can_be_discharged(battype):
    schedule = _discharge_all(battype)
    # 10 kWh im Akku -> 10 kWh Entladung (Batterieseite), am AC-Knoten 9 kWh.
    assert sum(e["discharge_kw"] for e in schedule) == pytest.approx(10.0, abs=0.05)


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_soc_forecast_drops_by_discharge(battype):
    schedule = _discharge_all(battype)
    prev = 10.0
    for e in schedule:
        assert prev - e["soc_kwh"] == pytest.approx(e["discharge_kw"] - e["charge_kw"], abs=0.02), e
        prev = e["soc_kwh"]
