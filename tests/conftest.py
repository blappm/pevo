"""Gemeinsame Test-Infrastruktur für linopt-battery.

Das Skript heisst ``linopt-battery.py`` (mit Bindestrich) und importiert
``rrdtool``, das auf Entwicklungsrechnern meist fehlt.  Wir laden es daher
über importlib und ersetzen ``rrdtool`` durch einen leeren Stub.
"""
import importlib.util
import pathlib
import sys
import types

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "src" / "linopt-battery" / "linopt-battery.py"


def _load_module():
    if "rrdtool" not in sys.modules:
        sys.modules["rrdtool"] = types.ModuleType("rrdtool")
    spec = importlib.util.spec_from_file_location("linopt_battery", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lo = _load_module()


@pytest.fixture
def linopt():
    return lo


def opt_kwargs(N=48, **overrides):
    """Vollständiger Parametersatz für optimize_system_schedule().

    Standard: 60-Minuten-Auflösung, Start um Mitternacht, keine PV, kein
    Verbrauch, alle Preise 0, DC-Batterie 10 kWh, Markt-Modus überall aus
    (also Eigenverbrauch).  Tests überschreiben nur, was sie brauchen.
    """
    kw = dict(
        capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0,
        current_soc_pct=50.0, min_soc_pct=0.0, max_soc_pct=100.0,
        buy_profile=[0.0] * N, sell_profile=[0.0] * N,
        pv_forecast_profile=[0.0] * N, consumption_profile=[0.0] * N,
        flex_kw=0.0, flex_hours=0, flex_price_threshold=0.0, flex_already_run=0,
        start_step_of_day=0, step_minutes=60,
        min_charge_trigger=0.0, min_discharge_trigger=0.0, eff=0.95,
        amortization_cost=0.0, economic_threshold=0.0,
        min_export_yesterday=0.0, min_export_today=0.0, min_export_tomorrow=0.0,
        max_export_yesterday=0.0, max_export_today=0.0, max_export_tomorrow=0.0,
        selfc_yesterday_evening=True, selfc_today_morning=True, selfc_today_evening=True,
        selfc_tomorrow_morning=True, selfc_tomorrow_evening=True, selfc_overtomorrow_morning=True,
        export_spread_yesterday=0.0, export_spread_today=0.0, export_spread_tomorrow=0.0,
        charge_incentive_mode="none", discharge_incentive_mode="none",
        market_premium=0.0, battype="DC", sellsource_missing=False,
        peak_shaving_kw=None, max_grid_kw=44.5,
    )
    kw.update(overrides)
    return kw


def market_mode(**kw):
    """Setzt alle Tageshälften auf Markt-Modus."""
    for k in ("selfc_yesterday_evening", "selfc_today_morning", "selfc_today_evening",
              "selfc_tomorrow_morning", "selfc_tomorrow_evening", "selfc_overtomorrow_morning"):
        kw[k] = False
    return kw


def run(**overrides):
    schedule = lo.optimize_system_schedule(**opt_kwargs(**overrides))
    assert schedule, "Solver hat keine Lösung gefunden"
    return schedule


def run_main(argv, monkeypatch, rrd_pv=None, rrd_cons=None, steps=48):
    """Führt main() mit den gegebenen CLI-Argumenten aus.

    RRD-Prognosen werden durch rrd_pv/rrd_cons ersetzt (Standard: Nullen),
    der Optimierer selbst wird nicht ausgeführt: Zurück kommen die
    Keyword-Argumente, mit denen main() optimize_system_schedule() aufruft.
    main() endet an dieser Stelle; ein leerer Plan hiesse "keine Lösung"
    und beendete den Lauf mit Status 1.
    """
    captured = {}

    class _Stop(Exception):
        pass

    def fake_optimize(**kwargs):
        captured.update(kwargs)
        raise _Stop

    monkeypatch.setattr(lo, "fetch_raw_rrd_prognosen_from_midnight",
                        lambda step_minutes=60: (list(rrd_pv or [0.0] * steps),
                                                 list(rrd_cons or [0.0] * steps)))
    monkeypatch.setattr(lo, "optimize_system_schedule", fake_optimize)
    monkeypatch.setattr(sys, "argv", ["linopt-battery.py", *argv])
    try:
        lo.main()
    except _Stop:
        pass
    assert captured, "main() hat optimize_system_schedule() nicht aufgerufen"
    return captured


def base_argv(tarifs_yaml, date="05.12.2026:08:00"):
    return ["-c", "10", "--max-charge", "5", "--max-discharge", "5",
            "--current-soc", "50", "--tarifs-yaml", str(tarifs_yaml),
            "--date", date, "--amortization-cost", "0"]
