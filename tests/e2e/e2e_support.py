"""Helpers shared by the end-to-end tests of linopt-battery.

Kept out of ``conftest.py`` on purpose: all three test tiers have a
``conftest.py`` and pytest imports each of them as the module ``conftest``,
so ``from conftest import ...`` picks up whichever tier's conftest loaded
last.  A module with its own name has no such clash.
"""
import json
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / "src" / "linopt-battery" / "linopt-battery.py"
STUB = HERE / "rrdtool_stub"
CHART_DIR = pathlib.Path("/opt/rrd/tmp")

# The human-readable run writes its chart file to a hard-coded path in
# /opt/rrd/tmp; never run it where that folder exists (a live PEVO system).
needs_no_live_chart_dir = pytest.mark.skipif(
    CHART_DIR.exists(),
    reason="/opt/rrd/tmp exists: the human-readable run would overwrite the live chart file")


def entry(tarif, costs, ranges=("00:00-24:00",)):
    return {"tarif": tarif, "costs": costs, "weekday": list(ranges),
            "saturday": list(ranges), "sunday": list(ranges)}


def category(entries, start="01.01", end="31.12", **extra):
    return {"selectedtarif": "Std", **extra, "tariflists": [{
        "name": "Std", "start": start, "end": end,
        "tarifentries": {f"e{i}": e for i, e in enumerate(entries)}}]}


def tariffs(grid=None, imp=None, export=None):
    """A tariff YAML document; flat 0.20 grid, 0.10 import, 0.08 export by default."""
    return {"tarifs": {
        "grid": grid or category([entry("G", "0.20")]),
        "import": imp or category([entry("I", "0.10")]),
        "export": export or category([entry("E", "0.08")]),
    }}


class Run:
    def __init__(self, proc):
        self.proc = proc
        self.out = proc.stdout
        self.err = proc.stderr
        self.code = proc.returncode

    @property
    def plan(self):
        """The JSON plan printed by --json-output (its last stdout line)."""
        lines = self.out.strip().splitlines()
        assert lines and lines[-1].startswith("["), self.out + self.err
        return json.loads(lines[-1])


def modes(plan):
    """One letter per plan step: M (FALL 1, market) or S (FALL 2, self-consumption).

    Any other debug_mode shows as "?", so a renamed or new mode fails the test.
    """
    return "".join("M" if e["debug_mode"].startswith("FALL 1") else
                   "S" if e["debug_mode"].startswith("FALL 2") else "?"
                   for e in plan)


def opmode_line(out, name):
    """The stdout line that starts with the given mode flag name."""
    return next(line for line in out.splitlines() if line.strip().startswith(name))
