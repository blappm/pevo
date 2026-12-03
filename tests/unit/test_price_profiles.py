"""72-hour price profiles and the daily min/max export price -- roadmap Phase 2.

calculate_48h_profiles() builds the buy price (grid + import) and the sell
price (export) for 72 hours from midnight of the start day; it samples the
tariff in the middle of each step and picks weekday/saturday/sunday per
step.  get_minmax_export_for_day() scans one calendar day of the export
tariff, sampling at the start of each step.
"""
from datetime import datetime

import pytest

FRI = datetime(2026, 1, 16)   # Friday; the 72 h window covers Fri, Sat, Sun
SAT = datetime(2026, 1, 17)
WED = datetime(2026, 1, 14)

ALL_DAY = ["00:00-24:00"]


def entry(tarif, costs, **ranges):
    return {"tarif": tarif, "costs": costs, **ranges}


def category(entries, holidaystarif=None, **extra):
    lst = {"name": "Std", "start": "01.01", "end": "31.12",
           "tarifentries": {f"e{i}": e for i, e in enumerate(entries)}}
    if holidaystarif is not None:
        lst["holidaystarif"] = holidaystarif
    return {"selectedtarif": "Std", "tariflists": [lst], **extra}


def flat(costs):
    """A tariff with one price all day, every day type."""
    return category([entry("X", costs, weekday=ALL_DAY,
                           saturday=ALL_DAY, sunday=ALL_DAY)])


DYN = {"tarifs": {"grid_name_key": "Std", "import_name_key": "Std",
                  "export_name_key": "Std"}}


def profiles(linopt, grid=None, imp=None, export=None, start=WED,
             holiday=False, step=60):
    root = {"grid": grid or flat("0.0"), "import": imp or flat("0.0"),
            "export": export or flat("0.0")}
    return linopt.calculate_48h_profiles(root, DYN, start, holiday,
                                         step_minutes=step)


def minmax(linopt, export, day, holiday=False, step=60):
    root = {"grid": flat("0.0"), "import": flat("0.0"), "export": export}
    return linopt.get_minmax_export_for_day(day, root, DYN, holiday,
                                            step_minutes=step)


# Day/night grid tariff changing at 06:00 and 22:00.  The night entry is
# listed first, so at exactly 06:00 (both ranges include it) night wins.
DAY_NIGHT = category([
    entry("NT", "0.20", weekday=["00:00-06:00", "22:00-24:00"]),
    entry("HT", "0.30", weekday=["06:00-22:00"]),
])


# --- buy and sell price ------------------------------------------------------

def test_buy_price_is_grid_plus_import_including_fees(linopt):
    grid = category([entry("G", "0.10", weekday=ALL_DAY)], fees="0.01")
    imp = category([entry("I", "0.20", weekday=ALL_DAY)], fees="0.02")
    buy, _ = profiles(linopt, grid=grid, imp=imp)
    assert buy[12] == pytest.approx(0.33)


def test_sell_price_is_the_export_price_with_hkn_only_when_positive(linopt):
    export = category([
        entry("NEG", "-0.05", weekday=["00:00-05:59"]),
        entry("POS", "0.08", weekday=["06:00-24:00"]),
    ], hkn="0.02")
    grid = category([entry("G", "0.25", weekday=ALL_DAY)])
    buy, sell = profiles(linopt, grid=grid, export=export)
    assert sell[3] == pytest.approx(-0.05)
    assert sell[12] == pytest.approx(0.10)
    assert buy[12] == pytest.approx(0.25)   # export never leaks into buy


def test_prices_are_rounded_to_four_decimals(linopt):
    grid = category([entry("G", "0.123456", weekday=ALL_DAY)])
    export = category([entry("E", "0.098765", weekday=ALL_DAY)])
    buy, sell = profiles(linopt, grid=grid, export=export)
    assert buy[0] == 0.1235
    assert sell[0] == 0.0988


# --- length and step size ----------------------------------------------------

@pytest.mark.parametrize("step, length", [(60, 72), (15, 288)])
def test_profile_covers_72_hours(linopt, step, length):
    buy, sell = profiles(linopt, step=step)
    assert len(buy) == length
    assert len(sell) == length


def test_quarter_hour_profile_repeats_each_hourly_price_four_times(linopt):
    hourly, _ = profiles(linopt, grid=DAY_NIGHT)
    quarter, _ = profiles(linopt, grid=DAY_NIGHT, step=15)
    assert quarter == [p for p in hourly for _ in range(4)]


# --- where in the step the tariff is sampled --------------------------------

def test_hourly_tariff_is_sampled_at_half_past(linopt):
    buy, _ = profiles(linopt, grid=DAY_NIGHT)
    # The 06:00-07:00 step is priced at 06:30 -> day tariff, although at
    # 06:00 itself the night tariff (listed first) would match.
    assert buy[5] == pytest.approx(0.20)
    assert buy[6] == pytest.approx(0.30)
    assert buy[21] == pytest.approx(0.30)
    assert buy[22] == pytest.approx(0.20)


def test_short_tariff_window_is_seen_only_if_it_covers_mid_step(linopt):
    grid = category([
        entry("PEAK", "0.90", weekday=["12:25-12:35"]),
        entry("BASE", "0.30", weekday=ALL_DAY),
    ])
    buy, _ = profiles(linopt, grid=grid)
    assert buy[12] == pytest.approx(0.90)
    assert buy[11] == pytest.approx(0.30)
    assert buy[13] == pytest.approx(0.30)


def test_quarter_hour_step_is_sampled_seven_minutes_in(linopt):
    grid = category([
        entry("PEAK", "0.90", weekday=["12:07-12:07"]),
        entry("BASE", "0.30", weekday=ALL_DAY),
    ])
    buy, _ = profiles(linopt, grid=grid, step=15)
    assert buy[48] == pytest.approx(0.90)   # 12:00-12:15 step, sampled 12:07
    assert buy[47] == pytest.approx(0.30)
    assert buy[49] == pytest.approx(0.30)


# --- days in the 72 h window -------------------------------------------------

WEEK_TYPES = category([
    entry("WD", "0.30", weekday=ALL_DAY),
    entry("SA", "0.18", saturday=ALL_DAY),
    entry("SU", "0.12", sunday=ALL_DAY),
])


def test_day_type_switches_at_midnight(linopt):
    buy, _ = profiles(linopt, grid=WEEK_TYPES, start=FRI)
    assert buy[:24] == [0.30] * 24
    assert buy[24:48] == [0.18] * 24
    assert buy[48:] == [0.12] * 24


def test_day_type_switches_at_midnight_at_quarter_hour_steps(linopt):
    buy, _ = profiles(linopt, grid=WEEK_TYPES, start=FRI, step=15)
    assert buy[:96] == [0.30] * 96
    assert buy[96:192] == [0.18] * 96
    assert buy[192:] == [0.12] * 96


def test_profile_starts_at_midnight_whatever_the_start_time(linopt):
    late_friday = FRI.replace(hour=17, minute=42)
    assert profiles(linopt, grid=WEEK_TYPES, start=late_friday) == \
        profiles(linopt, grid=WEEK_TYPES, start=FRI)
    buy, _ = profiles(linopt, grid=DAY_NIGHT, start=WED.replace(hour=15))
    assert buy[0] == pytest.approx(0.20)   # 00:30 night tariff, not 15:30


# --- holidays ----------------------------------------------------------------

def test_holiday_flag_reaches_the_lookup_for_all_three_days(linopt):
    grid = category([
        entry("HT", "0.30", weekday=ALL_DAY, saturday=ALL_DAY, sunday=ALL_DAY),
        entry("FT", "0.11"),
    ], holidaystarif="FT")
    normal, _ = profiles(linopt, grid=grid, start=FRI)
    holiday, _ = profiles(linopt, grid=grid, start=FRI, holiday=True)
    assert normal == [0.30] * 72
    assert holiday == [0.11] * 72


# --- daily min/max export price ---------------------------------------------

# Saturday: 0.05 in the first hour, 0.25 in the last, 0.10 otherwise.
# Friday and Sunday carry prices outside that band, so scanning the wrong day
# or too many steps shows up in the result.
EXPORT_DAYS = category([
    entry("S_EARLY", "0.05", saturday=["00:00-00:59"]),
    entry("S_LATE", "0.25", saturday=["23:00-24:00"]),
    entry("S_DAY", "0.10", saturday=ALL_DAY),
    entry("WD", "-0.20", weekday=ALL_DAY),
    entry("SU", "0.90", sunday=ALL_DAY),
])


@pytest.mark.parametrize("step", [60, 15])
def test_minmax_scans_exactly_the_target_day(linopt, step):
    assert minmax(linopt, EXPORT_DAYS, SAT, step=step) == \
        pytest.approx((0.05, 0.25))


def test_minmax_scans_from_midnight_whatever_the_time(linopt):
    assert minmax(linopt, EXPORT_DAYS, SAT.replace(hour=13, minute=20)) == \
        pytest.approx((0.05, 0.25))


def test_minmax_uses_the_day_type_of_the_target_day(linopt):
    assert minmax(linopt, EXPORT_DAYS, FRI) == pytest.approx((-0.20, -0.20))
    assert minmax(linopt, EXPORT_DAYS, SAT.replace(day=18)) == \
        pytest.approx((0.90, 0.90))


def test_minmax_samples_at_the_start_of_each_step(linopt):
    # Unlike the profile (sampled at half past), the scan looks at hh:00, so
    # a window 12:00-12:10 is seen and one 13:25-13:35 is not.
    export = category([
        entry("PEAK", "0.70", weekday=["12:00-12:10"]),
        entry("DIP", "-0.40", weekday=["13:25-13:35"]),
        entry("BASE", "0.10", weekday=ALL_DAY),
    ])
    assert minmax(linopt, export, WED) == pytest.approx((0.10, 0.70))


def test_minmax_includes_hkn_and_honours_the_holiday_flag(linopt):
    export = category([
        entry("HT", "0.08", weekday=["06:00-22:00"]),
        entry("NT", "0.04", weekday=["00:00-05:59", "22:01-24:00"]),
        entry("FT", "0.02"),
    ], holidaystarif="FT", hkn="0.01")
    assert minmax(linopt, export, WED) == pytest.approx((0.05, 0.09))
    assert minmax(linopt, export, WED, holiday=True) == \
        pytest.approx((0.03, 0.03))
