"""Shared setup for the integration tests of linopt-battery.

Loads ``linopt-battery.py`` (hyphenated script name, so not importable by
name) with an empty stand-in ``rrdtool`` module unless one has already been
imported -- the same scaffold as in tests/unit.  ``plan()`` runs the 48 h optimiser with
the command-line defaults, except two: ``min_charge_trigger`` is 0 (the
command line has 0.1), so small charge powers are not zeroed, and all six
``selfc_*`` half-days are self-consumption (the command line derives them
from the export-price spread).  Each test overrides what it cares about.
"""
import importlib.util
import pathlib
import sys
import types

import pytest

SCRIPT = (pathlib.Path(__file__).resolve().parents[2]
          / "src" / "linopt-battery" / "linopt-battery.py")


def _load_linopt():
    if "rrdtool" not in sys.modules:
        sys.modules["rrdtool"] = types.ModuleType("rrdtool")
    spec = importlib.util.spec_from_file_location("linopt_battery_integration", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINOPT = _load_linopt()


def _plan(step_minutes=60, buy=0.30, sell=0.10, pv=0.0, load=0.0, **overrides):
    """Run optimize_system_schedule; scalar profiles are repeated over 48 h."""
    n = 48 * (60 // step_minutes)

    def profile(value):
        return [float(value)] * n if not isinstance(value, (list, tuple)) else list(value)

    args = dict(
        capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0,
        current_soc_pct=50.0, min_soc_pct=10.0, max_soc_pct=100.0,
        buy_profile=profile(buy), sell_profile=profile(sell),
        pv_forecast_profile=profile(pv), consumption_profile=profile(load),
        flex_kw=99.0, flex_hours=-1, flex_price_threshold=0.0, flex_already_run=0.0,
        start_step_of_day=0, step_minutes=step_minutes,
        min_charge_trigger=0.0, min_discharge_trigger=0.0, eff=0.95,
        amortization_cost=0.04, economic_threshold=0.04,
        min_export_yesterday=0.0, min_export_today=0.0, min_export_tomorrow=0.0,
        max_export_yesterday=0.0, max_export_today=0.0, max_export_tomorrow=0.0,
        selfc_yesterday_evening=True, selfc_today_morning=True,
        selfc_today_evening=True, selfc_tomorrow_morning=True,
        selfc_tomorrow_evening=True, selfc_overtomorrow_morning=True,
        export_spread_yesterday=0.0, export_spread_today=0.0,
        export_spread_tomorrow=0.0, battype="DC", max_grid_kw=44.5,
    )
    args.update(overrides)
    return _LINOPT.optimize_system_schedule(**args)


@pytest.fixture(scope="session")
def linopt():
    """The loaded linopt-battery.py module."""
    return _LINOPT


@pytest.fixture(scope="session")
def plan():
    """Run the optimiser: plan(pv=..., load=..., sell=..., flex_hours=..., ...)."""
    return _plan
