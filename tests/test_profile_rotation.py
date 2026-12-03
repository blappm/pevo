"""PV-/Verbrauchsprofile: Nur RRD-Profile (ab Mitternacht) werden auf die
Startstunde verschoben, CLI-Profile beginnen bereits beim aktuellen Schritt.
"""
import json

import pytest

from conftest import base_argv, run_main

RRD = [float(i) for i in range(48)]          # ab Mitternacht
CLI = [100.0 + i for i in range(48)]          # ab jetzt
START = 14
ROTATED = (RRD[START:] + RRD[:START])[:48]


@pytest.fixture
def tarifs(tmp_path):
    p = tmp_path / "tarifs.yaml"
    p.write_text("tarifs: {}\n")
    return p


def _run(tarifs, monkeypatch, *extra):
    argv = base_argv(tarifs, f"05.12.2026:{START:02d}:00") + list(extra)
    return run_main(argv, monkeypatch, rrd_pv=RRD, rrd_cons=RRD)


def test_only_pv_from_cli(tarifs, monkeypatch):
    kw = _run(tarifs, monkeypatch, "--pv-forecast", json.dumps(CLI))
    assert kw["pv_forecast_profile"] == CLI
    assert kw["consumption_profile"] == ROTATED


def test_only_consumption_from_cli(tarifs, monkeypatch):
    kw = _run(tarifs, monkeypatch, "--consumption", json.dumps(CLI))
    assert kw["pv_forecast_profile"] == ROTATED
    assert kw["consumption_profile"] == CLI


def test_both_from_rrd(tarifs, monkeypatch):
    kw = _run(tarifs, monkeypatch)
    assert kw["pv_forecast_profile"] == ROTATED
    assert kw["consumption_profile"] == ROTATED


def test_both_from_cli(tarifs, monkeypatch):
    kw = _run(tarifs, monkeypatch, "--pv-forecast", json.dumps(CLI), "--consumption", json.dumps(CLI))
    assert kw["pv_forecast_profile"] == CLI
    assert kw["consumption_profile"] == CLI
