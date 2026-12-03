"""Tariff price lookup (get_aktueller_preis) -- roadmap Phase 1.

Pins how a price is found for one moment: which tariff list, which season,
which time range, holiday handling, and the fees / HKN premium added on top.
The caller decides weekday/saturday/sunday; here it is passed explicitly.
Unreadable dates are Phase 11 and not covered here.
"""
from datetime import datetime

import pytest

WED = datetime(2026, 1, 14)   # a Wednesday
SAT = datetime(2026, 1, 17)


def at(day, hour, minute=0):
    return day.replace(hour=hour, minute=minute)


def entry(tarif, costs, **ranges):
    """One tariff entry; ranges are weekday=[...], saturday=[...], sunday=[...]."""
    return {"tarif": tarif, "costs": costs, **ranges}


def tlist(entries, name="Std", start="01.01", end="31.12", holidaystarif=None):
    lst = {"name": name, "start": start, "end": end,
           "tarifentries": {f"e{i}": e for i, e in enumerate(entries)}}
    if holidaystarif is not None:
        lst["holidaystarif"] = holidaystarif
    return lst


def price(linopt, kat, category, when, tarifday="weekday", holiday=False,
          selected="Std"):
    """Call the lookup the way calculate_48h_profiles() does."""
    tarifs = {kat: category}
    config = {"tarifs": {f"{kat}_name_key": selected}}
    return linopt.get_aktueller_preis(
        kat, {"config_key": f"{kat}_name_key"}, tarifs, config,
        int(when.timestamp()), when.strftime("%d.%m.%Y"), when.year,
        tarifday, holiday, when.strftime("%H:%M"), False)


HT_NT = [
    entry("HT", "0.30", weekday=["07:00-20:00"]),
    entry("NT", "0.20", weekday=["00:00-07:00", "20:00-24:00"]),
]


# --- tariff list selection -------------------------------------------------

def test_missing_category_or_empty_list_costs_nothing(linopt):
    assert price(linopt, "grid", {}, at(WED, 12)) == 0.0
    assert price(linopt, "grid", {"tariflists": []}, at(WED, 12)) == 0.0


def test_only_the_selected_tariff_list_is_priced(linopt):
    category = {"tariflists": [
        tlist([entry("HT", "0.30", weekday=["00:00-24:00"])], name="A"),
        tlist([entry("HT", "0.50", weekday=["00:00-24:00"])], name="B"),
    ]}
    assert price(linopt, "grid", category, at(WED, 12), selected="B") == 0.50
    assert price(linopt, "grid", category, at(WED, 12), selected="A") == 0.30


def test_moment_outside_every_range_costs_nothing(linopt):
    category = {"tariflists": [tlist([entry("HT", "0.30", weekday=["08:00-17:00"])])]}
    assert price(linopt, "grid", category, at(WED, 18)) == 0.0


# --- time ranges -------------------------------------------------------------

@pytest.mark.parametrize("hour, minute, expected", [
    (3, 0, 0.20),     # early-morning NT range
    (7, 0, 0.30),     # HT starts at 07:00 (start is inclusive)
    (12, 0, 0.30),
    (20, 0, 0.30),    # HT still applies at exactly 20:00 (end is inclusive)
    (20, 30, 0.20),
    (23, 30, 0.20),   # "24:00" is read as 23:59
])
def test_weekday_time_ranges(linopt, hour, minute, expected):
    category = {"tariflists": [tlist(HT_NT)]}
    assert price(linopt, "grid", category, at(WED, hour, minute)) == pytest.approx(expected)


def test_only_the_ranges_for_the_given_day_type_apply(linopt):
    category = {"tariflists": [tlist([
        entry("HT", "0.30", weekday=["00:00-24:00"]),
        entry("WE", "0.18", saturday=["00:00-24:00"]),
        entry("SO", "0.12", sunday=["00:00-24:00"]),
    ])]}
    assert price(linopt, "grid", category, at(SAT, 12), tarifday="saturday") == 0.18
    assert price(linopt, "grid", category, at(SAT, 12), tarifday="sunday") == 0.12
    assert price(linopt, "grid", category, at(SAT, 12), tarifday="weekday") == 0.30


def test_overnight_range_covers_the_evening_but_not_the_early_morning(linopt):
    # Current behaviour, see findings log F5: a 22:00-06:00 range matches from
    # 22:00 to midnight only; between 00:00 and 06:00 no range matches at all.
    category = {"tariflists": [tlist([
        entry("NT", "0.15", weekday=["22:00-06:00"]),
        entry("HT", "0.30", weekday=["06:00-22:00"]),
    ])]}
    assert price(linopt, "grid", category, at(WED, 23)) == 0.15
    assert price(linopt, "grid", category, at(WED, 22)) == 0.15
    assert price(linopt, "grid", category, at(WED, 6)) == 0.30
    assert price(linopt, "grid", category, at(WED, 3)) == 0.0


# --- seasons -----------------------------------------------------------------

SEASONS = {"tariflists": [
    tlist([entry("S", "0.30", weekday=["00:00-24:00"])], start="01.04", end="30.09"),
    tlist([entry("W", "0.40", weekday=["00:00-24:00"])], start="01.10", end="31.03"),
]}


def test_season_window_picks_the_list_valid_on_that_date(linopt):
    assert price(linopt, "grid", SEASONS, datetime(2026, 7, 15, 12)) == 0.30
    assert price(linopt, "grid", SEASONS, datetime(2026, 11, 18, 12)) == 0.40


def test_season_crossing_new_year_does_not_apply_in_january_to_march(linopt):
    # Current behaviour, see findings log F6: a 01.10-31.03 season only
    # matches October to December of the queried year.
    assert price(linopt, "grid", SEASONS, datetime(2026, 1, 14, 12)) == 0.0
    assert price(linopt, "grid", SEASONS, datetime(2026, 3, 31, 12)) == 0.0


def test_season_dates_with_explicit_year(linopt):
    category = {"tariflists": [
        tlist([entry("A", "0.25", weekday=["00:00-24:00"])],
              start="01.01.2026", end="30.06.2026"),
    ]}
    assert price(linopt, "grid", category, datetime(2026, 6, 10, 12)) == 0.25
    assert price(linopt, "grid", category, datetime(2026, 7, 15, 12)) == 0.0


# --- holidays ----------------------------------------------------------------

def test_holiday_uses_the_holiday_tariff_regardless_of_time(linopt):
    category = {"tariflists": [tlist(HT_NT, holidaystarif="NT")]}
    assert price(linopt, "grid", category, at(WED, 12), holiday=True) == 0.20
    assert price(linopt, "grid", category, at(WED, 12), holiday=False) == 0.30


def test_holiday_without_holiday_tariff_uses_normal_time_ranges(linopt):
    for holidaystarif in ("-", None):
        category = {"tariflists": [tlist(HT_NT, holidaystarif=holidaystarif)]}
        assert price(linopt, "grid", category, at(WED, 12), holiday=True) == 0.30


# --- fees and HKN premium ----------------------------------------------------

@pytest.mark.parametrize("kat", ["grid", "import"])
def test_grid_and_import_prices_include_fees(linopt, kat):
    category = {"fees": "0.05", "tariflists": [tlist(HT_NT)]}
    assert price(linopt, kat, category, at(WED, 12)) == pytest.approx(0.35)
    assert price(linopt, kat, category, at(WED, 23)) == pytest.approx(0.25)


@pytest.mark.parametrize("fees", [" ", "", None])
def test_blank_fees_add_nothing(linopt, fees):
    category = {"fees": fees, "tariflists": [tlist(HT_NT)]} if fees is not None \
        else {"tariflists": [tlist(HT_NT)]}
    assert price(linopt, "grid", category, at(WED, 12)) == pytest.approx(0.30)


def test_no_fees_when_no_time_range_matches(linopt):
    category = {"fees": "0.05",
                "tariflists": [tlist([entry("HT", "0.30", weekday=["08:00-17:00"])])]}
    assert price(linopt, "grid", category, at(WED, 18)) == 0.0


@pytest.mark.parametrize("base, expected", [
    ("0.08", 0.10),    # positive export price: HKN premium added
    ("0.0", 0.0),      # zero: no premium
    ("-0.05", -0.05),  # negative: no premium
])
def test_export_adds_hkn_only_to_a_positive_price(linopt, base, expected):
    category = {"hkn": "0.02", "fees": "0.05",
                "tariflists": [tlist([entry("E", base, weekday=["00:00-24:00"])])]}
    assert price(linopt, "export", category, at(WED, 12)) == pytest.approx(expected)
