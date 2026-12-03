"""Shared setup for the unit tests of linopt-battery.

The program is a script named ``linopt-battery.py`` (hyphen, so not
importable by name) that imports ``rrdtool`` at the top.  rrdtool needs the
librrd system library, which development machines usually lack, so an empty
stand-in module is registered first -- only if no real rrdtool is present.
Unit tests that need RRD data patch the functions they use on this stand-in.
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
    spec = importlib.util.spec_from_file_location("linopt_battery_unit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINOPT = _load_linopt()


@pytest.fixture(scope="session")
def linopt():
    """The loaded linopt-battery.py module."""
    return _LINOPT
