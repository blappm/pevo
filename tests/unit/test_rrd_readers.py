"""RRD forecast and battery-level readers -- roadmap Phase 3.

fetch_raw_rrd_prognosen_from_midnight() reads the PV predictions (one RRD per
MPPT), the consumption prediction and the flex (wallbox) history from
/opt/rrd/pred/ and returns 48 h of PV and consumption from local midnight.
fetch_live_soe() reads the battery level from the first RRD in /opt/rrd/bat/.

The RRD files are written by other PEVO services, so rrdtool is replaced by
a fake that serves chosen rows (boundary).  The two folders are hard-coded,
so the file listing is faked too (scaffold -- retired by passing the folders
as parameters).  The fake fetch echoes the requested start time, so the
clock needs no patching; it also records each request, and one test pins
what is asked for (consolidation, start at local midnight, 48 h, step).
"""
import os
import syslog
import types
from datetime import datetime

import pytest

PRED = "/opt/rrd/pred/"
BAT = "/opt/rrd/bat/"
CONS = PRED + "predictions_cons.rrd"
CONS_TMP = PRED + "predictions_cons.rrd.tmp"
FLEX = PRED + "predictions_flex_history.rrd"
HOUR = 3600
QUARTER = 900


class FakeRRD:
    """Files on disk: path -> (row step in seconds, rows) or an exception."""

    def __init__(self, monkeypatch, linopt, files=None, last=None):
        self.files = files or {}
        self.last = last or {}
        self.fetches = []          # (path, cf, {"-s": int, "-e": int, "-r": int})
        monkeypatch.setattr(linopt, "rrdtool", types.SimpleNamespace(
            fetch=self.fetch, lastupdate=self.lastupdate))
        monkeypatch.setattr(linopt, "glob", types.SimpleNamespace(glob=self.glob))
        monkeypatch.setattr(linopt, "os", types.SimpleNamespace(path=types.SimpleNamespace(
            join=os.path.join, basename=os.path.basename, exists=self.exists)))

    def all_paths(self):
        return list(self.files) + list(self.last)

    def glob(self, pattern):
        folder = os.path.dirname(pattern) + "/"
        if pattern.endswith("*-*-*-*-*.rrd"):
            return [p for p in self.files if p.startswith(folder)
                    and os.path.basename(p).count("-") >= 4]
        return [p for p in self.all_paths() if p.startswith(folder)]

    def exists(self, path):
        return path in self.all_paths()

    def fetch(self, path, cf, *args):
        opts = dict(zip(args[::2], (int(v) for v in args[1::2])))
        self.fetches.append((path, cf, opts))
        content = self.files[path]
        if isinstance(content, Exception):
            raise content
        step, rows = content
        start = opts["-s"]
        return (start, start + len(rows) * step, step), ("value",), rows

    def lastupdate(self, path):
        content = self.last[path]
        if isinstance(content, Exception):
            raise content
        return content


def mppt(n):
    return PRED + f"pv-{n}-a-b-c.rrd"


def hourly(*values, hours=48):
    """Hourly single-value rows; values repeat to fill `hours` rows."""
    return HOUR, [(values[i % len(values)],) for i in range(hours)]


def read(linopt, step=60):
    return linopt.fetch_raw_rrd_prognosen_from_midnight(step_minutes=step)


def local_midnight():
    return int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


# --- what is asked of rrdtool -------------------------------------------------

@pytest.mark.parametrize("step", [60, 15])
def test_each_file_is_fetched_as_average_from_local_midnight_for_48_hours(
        linopt, monkeypatch, step):
    fake = FakeRRD(monkeypatch, linopt, {
        mppt(1): hourly(1.0), CONS: hourly(1.0), FLEX: hourly(1.0)})
    before = local_midnight()
    read(linopt, step)
    after = local_midnight()
    assert sorted(path for path, _, _ in fake.fetches) == sorted([mppt(1), CONS, FLEX])
    for path, cf, opts in fake.fetches:
        assert cf == "AVERAGE", path
        assert opts["-s"] in (before, after), path
        assert opts["-e"] - opts["-s"] == 48 * HOUR, path
        assert opts["-r"] == step * 60, path


# --- PV from the MPPT prediction files --------------------------------------

@pytest.mark.parametrize("step, length", [(60, 48), (15, 192)])
def test_profiles_cover_48_hours(linopt, monkeypatch, step, length):
    FakeRRD(monkeypatch, linopt, {mppt(1): hourly(100.0)})
    pv, cons = read(linopt, step)
    assert len(pv) == length
    assert len(cons) == length


def test_pv_of_several_mppts_is_summed_per_hour(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        mppt(1): hourly(1000.0, 2000.0),
        mppt(2): hourly(500.0, 300.0),
    })
    pv, _ = read(linopt)
    assert pv[0] == pytest.approx(1500.0)
    assert pv[1] == pytest.approx(2300.0)
    assert pv[47] == pytest.approx(2300.0)


def test_quarter_hour_pv_rows_are_averaged_per_mppt_then_summed(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        mppt(1): (QUARTER, [(v,) for v in (100.0, 200.0, 300.0, 400.0)] * 48),
        mppt(2): (QUARTER, [(v,) for v in (1000.0, 1000.0, 1000.0, 3000.0)] * 48),
    })
    pv, _ = read(linopt)
    assert pv[0] == pytest.approx(250.0 + 1500.0)
    assert pv[47] == pytest.approx(1750.0)


def test_gap_in_one_mppt_is_filled_by_scaling_up_the_others(linopt, monkeypatch):
    # The hour's total is divided by the average number of rows per MPPT, so
    # an hour where one of two MPPTs has no value counts the other one twice.
    FakeRRD(monkeypatch, linopt, {
        mppt(1): (HOUR, [(None,)] + [(1000.0,)] * 47),
        mppt(2): hourly(500.0),
    })
    pv, _ = read(linopt)
    assert pv[0] == pytest.approx(1000.0)
    assert pv[1] == pytest.approx(1500.0)


def test_tmp_prediction_files_are_not_read(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        mppt(1): hourly(1000.0),
        PRED + "pv-9-a-b-c.tmp.rrd": hourly(7777.0),
    })
    pv, _ = read(linopt)
    assert pv[0] == pytest.approx(1000.0)


def test_unreadable_mppt_file_is_left_out(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        mppt(1): hourly(1000.0),
        mppt(2): OSError("broken"),
    })
    pv, _ = read(linopt)
    assert pv[0] == pytest.approx(1000.0)


def test_empty_rows_give_zero(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {mppt(1): hourly(None), CONS: hourly(None)})
    pv, cons = read(linopt)
    assert pv == [0.0] * 48
    assert cons == [0.0] * 48


# --- consumption and the flex history ---------------------------------------

def test_consumption_is_read_from_its_own_file(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {mppt(1): hourly(9.0), CONS: hourly(400.0, 600.0)})
    _, cons = read(linopt)
    assert cons[0] == pytest.approx(400.0)
    assert cons[1] == pytest.approx(600.0)


def test_consumption_falls_back_to_the_tmp_file(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {CONS_TMP: hourly(321.0)})
    _, cons = read(linopt)
    assert cons[5] == pytest.approx(321.0)


def test_consumption_prefers_the_regular_file_over_the_tmp_file(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {CONS: hourly(400.0), CONS_TMP: hourly(999.0)})
    _, cons = read(linopt)
    assert cons[5] == pytest.approx(400.0)


def flex_rows(rows):
    """Hourly (power, wallbox-mode) rows."""
    return HOUR, rows + [(0.0, 0.0)] * (48 - len(rows))


def test_flex_power_is_deducted_only_while_the_wallbox_mode_is_on(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        CONS: hourly(1000.0),
        FLEX: flex_rows([(300.0, 1.0), (300.0, 0.0), (300.0, 0.5),
                         (300.0, 0.51), (None, 1.0), (300.0, None)]),
    })
    _, cons = read(linopt)
    assert cons[:6] == pytest.approx([700.0, 1000.0, 1000.0, 700.0, 1000.0, 1000.0])


def test_flex_deduction_never_drives_consumption_below_zero(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        CONS: hourly(200.0),
        FLEX: flex_rows([(500.0, 1.0)]),
    })
    _, cons = read(linopt)
    assert cons[0] == 0.0
    assert cons[1] == pytest.approx(200.0)


# --- hourly rows at quarter-hour resolution ---------------------------------

def test_hourly_row_fills_the_four_quarter_hours_it_covers(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, {
        mppt(1): hourly(100.0, 200.0),
        CONS: hourly(40.0, 80.0),
    })
    pv, cons = read(linopt, step=15)
    assert pv[:8] == pytest.approx([100.0] * 4 + [200.0] * 4)
    assert cons[:8] == pytest.approx([40.0] * 4 + [80.0] * 4)
    assert pv[188:] == pytest.approx([200.0] * 4)


# --- live battery level ------------------------------------------------------

def soe(linopt):
    return linopt.fetch_live_soe()


def test_battery_level_from_the_soe_value(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, last={
        BAT + "bat1.rrd": {"ds": {"p": "1.0", "u": "2.0", "x": "3.0", "soe": "7.25"}}})
    assert soe(linopt) == 7.25


@pytest.mark.parametrize("ds", [
    {"p": "1.0", "u": "2.0", "level": "6.5"},
    {"p": "1.0", "u": "2.0", "level": "6.5", "z": "9"},
])
def test_battery_level_falls_back_to_the_third_value(linopt, monkeypatch, ds):
    FakeRRD(monkeypatch, linopt, last={BAT + "bat1.rrd": {"ds": ds}})
    assert soe(linopt) == 6.5


def test_battery_level_is_none_with_fewer_than_three_values(linopt, monkeypatch):
    FakeRRD(monkeypatch, linopt, last={
        BAT + "bat1.rrd": {"ds": {"p": "1.0", "u": "2.0"}}})
    assert soe(linopt) is None


def test_battery_level_is_none_without_a_battery_rrd(linopt, monkeypatch, syslog_messages):
    FakeRRD(monkeypatch, linopt, {mppt(1): hourly(1.0)})
    assert soe(linopt) is None
    assert syslog_messages == [
        (syslog.LOG_ERR, "Fehler: Keine active Batterie-RRD im Verzeichnis gefunden.")]


def test_battery_level_is_none_when_reading_fails(linopt, monkeypatch, syslog_messages):
    FakeRRD(monkeypatch, linopt, last={BAT + "bat1.rrd": OSError("locked")})
    assert soe(linopt) is None
    assert syslog_messages == [
        (syslog.LOG_ERR, "Fehler beim Auslesen des Live-SOE aus bat1.rrd: locked")]
