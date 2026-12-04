"""Tagesgrenzen im 48h-Fenster: Index t zählt ab JETZT, nicht ab Mitternacht.

Heute umfasst t < steps_left_today, morgen die nächsten steps_per_day
Schritte.  Die Entladesperre (6g) und die Tagesziele (PART 7) verwendeten
stattdessen t < steps_per_day und rechneten Stunden von morgen zu heute.
"""
import pytest

from conftest import market_mode, run

N = 48


def test_discharge_lock_uses_tomorrows_charge_price_for_tomorrow_afternoon():
    # Start 18:00 -> t=20 ist morgen 14:00 Uhr.  Ladepreisbasis dort ist
    # der Mittagspreis von MORGEN (0.0), nicht von heute (0.30).
    sell = [0.0] * N
    sell[20] = 0.20
    schedule = run(**market_mode(
        start_step_of_day=18,
        current_soc_pct=100.0,
        sell_profile=sell, buy_profile=[0.30] * N,
        min_export_today=0.30, min_export_tomorrow=0.0,
    ))
    assert schedule[20]["discharge_kw"] > 0


def test_today_target_ignores_tomorrows_prices():
    # Start 06:00 -> heute sind t=0..17.  PV-Überschuss 10-14 Uhr zu 0.10;
    # das lohnt sich nur, wenn der Abend HEUTE mehr bringt.  Der hohe Preis
    # um t=20 (morgen 02:00) ist gesperrt und gehört nicht zu heute; er darf
    # das Ladeziel für heute nicht hochtreiben.
    pv = [0.0] * N
    for t in range(4, 9):
        pv[t] = 5.0
    sell = [0.0] * N
    for t in range(4, 9):
        sell[t] = 0.10
    sell[20] = 0.50
    schedule = run(**market_mode(
        start_step_of_day=6,
        current_soc_pct=0.0,
        pv_forecast_profile=pv,
        sell_profile=sell, buy_profile=[0.30] * N,
        # Sperrt die Entladung um t=20 (6g: Erlös < Ladepreis/eff).
        min_export_today=1.0,
    ))
    assert sum(e["charge_kw"] for e in schedule) == pytest.approx(0.0, abs=0.05)
