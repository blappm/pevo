"""Unlesbare Zahlen in tarifs.yaml halten den Lauf an.

Ein Preis, eine Gebühr oder ein HKN-Zuschlag, den float() nicht lesen kann
(z. B. "0,30" mit Dezimalkomma), ergab bisher stillschweigend den Preis 0.0
oder liess den Zuschlag weg.  Jetzt endet der Lauf mit Status 1 und einer
Meldung auf stderr, die Kategorie, Tarifliste, Eintrag und Wert nennt.
Leere oder fehlende fees/hkn bleiben "kein Zuschlag".
"""
import subprocess
import sys
from datetime import datetime

import pytest
import yaml

from conftest import SCRIPT, base_argv, lo

WED_NOON = "14.01.2026:12:00"


def category(costs="0.30", **extra):
    return {"selectedtarif": "Std", **extra, "tariflists": [{
        "name": "Std", "start": "01.01", "end": "31.12",
        "tarifentries": {"tag": {"tarif": "T", "costs": costs,
                                 "weekday": ["00:00-24:00"], "saturday": ["00:00-24:00"],
                                 "sunday": ["00:00-24:00"]}}}]}


def price(kat, cat, when):
    root = {kat: cat}
    config = {"tarifs": {f"{kat}_name_key": "Std"}}
    return lo.get_aktueller_preis(
        kat, {"config_key": f"{kat}_name_key"}, root, config, int(when.timestamp()),
        when.strftime("%d.%m.%Y"), when.year, "weekday", False, when.strftime("%H:%M"), False)


def run_script(tmp_path, tarifs):
    """Startet linopt-battery.py als eigenen Prozess, wie PEVO es tut."""
    path = tmp_path / "tarifs.yaml"
    path.write_text(yaml.safe_dump({"tarifs": tarifs}))
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "rrdtool.py").write_text(
        "def fetch(*a, **k):\n    raise RuntimeError('kein RRD im Test')\n"
        "def lastupdate(*a, **k):\n    raise RuntimeError('kein RRD im Test')\n")
    argv = base_argv(path, date=WED_NOON) + [
        "--pv-forecast", str([0.0] * 48), "--consumption", str([0.0] * 48), "--json-output"]
    return subprocess.run([sys.executable, str(SCRIPT), *argv], capture_output=True, text=True,
                          cwd=tmp_path, env={"PYTHONPATH": str(stub), "PATH": "/usr/bin:/bin"},
                          timeout=300)


@pytest.mark.parametrize("kat, cat, value", [
    ("grid", category(costs="0,30"), "0,30"),
    ("grid", category(fees="0,05"), "0,05"),
    ("import", category(fees="abc"), "abc"),
    ("export", category(costs="0.08", hkn="0,02"), "0,02"),
])
def test_unreadable_number_stops_the_run(tmp_path, kat, cat, value):
    r = run_script(tmp_path, {kat: cat})
    assert r.returncode == 1, r.stdout + r.stderr
    assert kat in r.stderr
    assert repr(value) in r.stderr or value in r.stderr
    assert "Traceback" not in r.stderr
    assert "[{" not in r.stdout


@pytest.mark.parametrize("fees", ["", " ", None])
def test_blank_or_null_fees_add_nothing(fees):
    assert price("grid", category(fees=fees), datetime(2026, 1, 14, 12)) == pytest.approx(0.30)


def test_readable_numbers_still_plan(tmp_path):
    r = run_script(tmp_path, {"grid": category(fees="0.05"),
                              "export": category(costs="0.08", hkn="0.02")})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1].startswith("[{")
