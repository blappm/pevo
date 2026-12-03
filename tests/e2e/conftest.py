"""Shared setup for the end-to-end tests of linopt-battery.

Runs ``linopt-battery.py`` as its own process, the way PEVO calls it, with
the rrdtool stand-in in ``rrdtool_stub/`` first on PYTHONPATH and a tariff
YAML written to a temporary folder.  PV and consumption always come from
the command line, so no RRD file is needed.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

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


@pytest.fixture
def run(tmp_path):
    """run(*cli_args, tariff_doc=None, pv=0.0, load=0.0, steps=48)."""
    def _run(*args, tariff_doc=None, pv=0.0, load=0.0, steps=48):
        yaml_path = tmp_path / "tarifs.yaml"
        yaml_path.write_text(yaml.safe_dump(tariff_doc or tariffs()))
        pv_list = pv if isinstance(pv, list) else [pv] * steps
        load_list = load if isinstance(load, list) else [load] * steps
        cmd = [sys.executable, str(SCRIPT), "--tarifs-yaml", str(yaml_path),
               "-c", "10", "--max-charge", "5", "--max-discharge", "5",
               "--pv-forecast", json.dumps(pv_list),
               "--consumption", json.dumps(load_list), *args]
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(STUB)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env,
                              cwd=tmp_path, timeout=300)
        return Run(proc)
    return _run
