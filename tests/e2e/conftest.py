"""Shared setup for the end-to-end tests of linopt-battery.

Runs ``linopt-battery.py`` as its own process, the way PEVO calls it, with
the rrdtool stand-in in ``rrdtool_stub/`` first on PYTHONPATH and a tariff
YAML written to a temporary folder.  PV and consumption always come from
the command line, so no RRD file is needed.  Plain helpers live in
``e2e_support.py``; this file holds only fixtures.
"""
import json
import os
import subprocess
import sys

import pytest
import yaml

from .e2e_support import SCRIPT, STUB, Run, tariffs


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
