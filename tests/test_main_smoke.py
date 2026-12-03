"""Grundtest: main() liest Argumente und Tarife und ruft den Optimierer auf."""
from conftest import base_argv, run_main


def test_main_passes_48h_profiles(tmp_path, monkeypatch):
    tarifs = tmp_path / "tarifs.yaml"
    tarifs.write_text("tarifs: {}\n")
    kw = run_main(base_argv(tarifs), monkeypatch)
    assert kw["start_step_of_day"] == 8
    assert len(kw["sell_profile"]) == 48
    assert len(kw["pv_forecast_profile"]) == 48
