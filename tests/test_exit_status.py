"""Fehler beenden den Lauf mit Status 1 und Meldung auf stderr.

PEVO liest den Plan von stdout und erkennt Fehler am Exit-Status.  Fehlende
oder unlesbare Eingaben und ein Optimierer ohne Lösung dürfen deshalb nicht
mit Status 0 und einer Textzeile auf stdout enden.
"""
import sys

import pytest

from conftest import base_argv, lo


@pytest.fixture
def tarifs(tmp_path):
    path = tmp_path / "tarifs.yaml"
    path.write_text("tarifs: {}\n")
    return path


def main_exit(argv, monkeypatch, capsys, rrd=lambda step_minutes=60: ([0.0] * 48, [0.0] * 48)):
    """Führt main() aus; liefert (Exit-Status, stdout, stderr)."""
    monkeypatch.setattr(lo, "fetch_raw_rrd_prognosen_from_midnight", rrd)
    monkeypatch.setattr(sys, "argv", ["linopt-battery.py", *argv])
    with pytest.raises(SystemExit) as exc:
        lo.main()
    out, err = capsys.readouterr()
    code = exc.value.code
    if isinstance(code, str):          # sys.exit("Meldung") schreibt die Meldung nach stderr
        err += code
        code = 1
    return code, out, err


@pytest.mark.parametrize("option, value, message", [
    ("--pv-forecast", "[0]", "müssen exakt 48 Werte angegeben werden (PV=1, Cons=48)"),
    ("--consumption", "[0]", "müssen exakt 48 Werte angegeben werden (PV=48, Cons=1)"),
    ("--pv-forecast", "[1,2", "Fehler beim Laden des PV-CLI-Profiles"),
    ("--consumption", "[1,2", "Fehler beim Laden des Consumption-CLI-Profiles"),
])
def test_unusable_pv_or_consumption_exits_1(tarifs, monkeypatch, capsys, option, value, message):
    code, out, err = main_exit(base_argv(tarifs) + [option, value, "--json-output"],
                               monkeypatch, capsys)
    assert code == 1
    assert message in err
    assert message not in out


def test_unreadable_rrd_profiles_exit_1(tarifs, monkeypatch, capsys):
    def broken(step_minutes=60):
        raise OSError("locked")
    code, out, err = main_exit(base_argv(tarifs) + ["--json-output"], monkeypatch, capsys,
                               rrd=broken)
    assert code == 1
    assert "Fehler beim Laden der RRD-Profile: locked" in err


def test_missing_live_battery_level_exits_1(tarifs, monkeypatch, capsys):
    monkeypatch.setattr(lo, "fetch_live_soe", lambda: None)
    argv = [a for a in base_argv(tarifs)]
    i = argv.index("--current-soc")
    del argv[i:i + 2]
    code, out, err = main_exit(argv + ["--json-output"], monkeypatch, capsys)
    assert code == 1
    assert "Live-SOE konnte nicht aus der RRD gelesen werden" in err


@pytest.mark.parametrize("json_output", [True, False])
def test_no_plan_exits_1(tarifs, monkeypatch, capsys, json_output):
    monkeypatch.setattr(lo, "optimize_system_schedule", lambda **kw: [])
    argv = base_argv(tarifs) + (["--json-output"] if json_output else [])
    code, out, err = main_exit(argv, monkeypatch, capsys)
    assert code == 1
    assert "Optimierung fehlgeschlagen." in err
    assert "Optimierung fehlgeschlagen." not in out


def test_a_plan_still_exits_normally(tarifs, monkeypatch, capsys):
    monkeypatch.setattr(lo, "fetch_raw_rrd_prognosen_from_midnight",
                        lambda step_minutes=60: ([0.0] * 48, [0.0] * 48))
    monkeypatch.setattr(sys, "argv", ["linopt-battery.py", *base_argv(tarifs), "--json-output"])
    lo.main()
    out, _ = capsys.readouterr()
    assert out.strip().splitlines()[-1].startswith("[{")
