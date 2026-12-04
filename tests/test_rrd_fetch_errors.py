"""Nicht lesbare Prognose-RRDs müssen im Syslog auftauchen.

fetch_raw_rrd_prognosen_from_midnight() liest PV-, Verbrauchs- und
Flex-RRDs.  Scheitert ein rrdtool.fetch, wird das Profil weiterhin mit
Nullen gefüllt -- aber der Fehler darf nicht still verschwinden.
"""
import pytest

from conftest import lo

PRED = "/opt/rrd/pred/"
MPPT = PRED + "a-b-c-d-e.rrd"
CONS = PRED + "predictions_cons.rrd"
FLEX = PRED + "predictions_flex_history.rrd"


@pytest.fixture
def syslog_records(monkeypatch):
    records = []
    monkeypatch.setattr(lo.syslog, "syslog",
                        lambda *args: records.append(args))
    return records


def _setup(monkeypatch, files, failing):
    """files: welche Prognose-RRDs existieren; failing: deren fetch wirft."""
    real_exists = lo.os.path.exists
    monkeypatch.setattr(lo.glob, "glob",
                        lambda pattern: [MPPT] if MPPT in files and pattern.startswith(PRED) else [])
    monkeypatch.setattr(lo.os.path, "exists",
                        lambda p: p in files if p.startswith(PRED) else real_exists(p))

    def fetch(path, *args):
        if path in failing:
            raise OSError(f"kaputt: {path}")
        # 48 Stundenwerte ab dem angefragten Start, alle 1.0
        start = int(args[args.index('-s') + 1])
        return (start, start + 48 * 3600, 3600), ("v", "m"), [(1.0, 1.0)] * 48

    monkeypatch.setattr(lo.rrdtool, "fetch", fetch, raising=False)


@pytest.mark.parametrize("bad", [MPPT, CONS, FLEX])
def test_failed_fetch_is_logged_with_file_name(monkeypatch, syslog_records, bad):
    _setup(monkeypatch, files={MPPT, CONS, FLEX}, failing={bad})

    lo.fetch_raw_rrd_prognosen_from_midnight(step_minutes=60)

    errors = [msg for prio, msg in syslog_records if prio == lo.syslog.LOG_ERR]
    assert len(errors) == 1, syslog_records
    assert bad.rsplit("/", 1)[1] in errors[0]
    assert "kaputt" in errors[0]


def test_failed_consumption_fetch_still_gives_zero_profile(monkeypatch, syslog_records):
    _setup(monkeypatch, files={MPPT, CONS}, failing={CONS})

    pv, cons = lo.fetch_raw_rrd_prognosen_from_midnight(step_minutes=60)

    assert cons == [0.0] * 48
    assert pv == pytest.approx([1.0] * 48)


def test_readable_files_log_no_error(monkeypatch, syslog_records):
    _setup(monkeypatch, files={MPPT, CONS, FLEX}, failing=set())

    lo.fetch_raw_rrd_prognosen_from_midnight(step_minutes=60)

    assert [r for r in syslog_records if r[0] == lo.syslog.LOG_ERR] == []
