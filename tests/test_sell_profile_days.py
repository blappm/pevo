"""Tageszuordnung des 72h-Verkaufsprofils.

Das Profil (aus den Tarifen oder per --sell-forecast) beginnt heute um
Mitternacht: Index 0-23 = heute, 24-47 = morgen, 48-71 = übermorgen.  So
wird auch das 48h-Fenster ab start_step_of_day geschnitten.  Die
Min/Max-Preise und der Abend-Erlös von gestern müssen dieselbe Zuordnung
verwenden.
"""
import json

import pytest

from conftest import base_argv, run_main

# Werktags: Mittag billig, Abend teuer.  Wochenende: flach und billig.
TARIFS = """
tarifs:
  export:
    selectedtarif: T1
    tariflists:
      - name: T1
        start: "01.01"
        end: "31.12"
        tarifentries:
          low:
            costs: 0.05
            weekday: ["00:00-12:00"]
            saturday: ["00:00-24:00"]
            sunday: ["00:00-24:00"]
          high:
            costs: 0.30
            weekday: ["12:00-24:00"]
"""

SATURDAY_08 = "05.12.2026:08:00"
SATURDAY_14 = "05.12.2026:14:00"


@pytest.fixture
def tarifs(tmp_path):
    p = tmp_path / "tarifs.yaml"
    p.write_text(TARIFS)
    return p


def _sell_forecast(today, tomorrow, overtomorrow):
    return json.dumps([today] * 24 + [tomorrow] * 24 + [overtomorrow] * 24)


def test_sell_forecast_index0_is_today(tarifs, monkeypatch):
    argv = base_argv(tarifs, SATURDAY_08) + ["--sell-forecast", _sell_forecast(0.10, 0.20, 0.30)]
    kw = run_main(argv, monkeypatch)
    assert kw["sell_profile"][0] == 0.10          # 48h-Fenster: jetzt = heute
    assert kw["min_export_today"] == pytest.approx(0.10)
    assert kw["max_export_today"] == pytest.approx(0.10)
    assert kw["min_export_tomorrow"] == pytest.approx(0.20)
    assert kw["max_export_tomorrow"] == pytest.approx(0.20)
    # Gestern ist nicht im Profil enthalten -> aus den Tarifen (Freitag).
    assert kw["min_export_yesterday"] == pytest.approx(0.05)
    assert kw["max_export_yesterday"] == pytest.approx(0.30)


@pytest.mark.parametrize("date", [SATURDAY_08, SATURDAY_14])
def test_yesterday_evening_revenue_uses_yesterdays_prices(tarifs, monkeypatch, date):
    # Freitag (gestern) hatte 0.05 mittags / 0.30 abends: Markthandel lohnte
    # sich, heute Vormittag bleibt Markt-Modus.  Der flache Samstag (heute)
    # darf nicht als "gestern Abend" gelesen werden.
    kw = run_main(base_argv(tarifs, date), monkeypatch)
    assert kw["selfc_yesterday_evening"] is False
    assert kw["selfc_today_morning"] is False
