"""Shared setup for the unit tests of linopt-battery.

The program is a script named ``linopt-battery.py`` (hyphen, so not
importable by name) that imports ``rrdtool`` at the top.  rrdtool needs the
librrd system library, which development machines usually lack, so an empty
stand-in module is registered first -- unless an ``rrdtool`` module has
already been imported (an installed but not yet imported rrdtool is replaced
too).  Unit tests that need RRD data replace ``rrdtool`` on the loaded
module with their own fake.

The program logs errors to syslog under its production tag
``pevo-interface-optimizer``.  Every unit test gets a recording stand-in
instead, so a test run never writes made-up errors to the host's journal;
``syslog_messages`` lists what a test logged.
"""
import importlib.util
import pathlib
import sys
import syslog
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


class _SyslogRecorder:
    """Takes syslog.syslog() calls; constants such as LOG_ERR come from syslog."""

    def __init__(self):
        self.messages = []

    def syslog(self, *args):
        priority, message = args if len(args) == 2 else (syslog.LOG_INFO, args[0])
        self.messages.append((priority, message))

    def __getattr__(self, name):
        return getattr(syslog, name)


@pytest.fixture(autouse=True)
def syslog_messages(monkeypatch):
    """(priority, message) pairs the code under test sent to syslog."""
    recorder = _SyslogRecorder()
    monkeypatch.setattr(_LINOPT, "syslog", recorder)
    return recorder.messages
