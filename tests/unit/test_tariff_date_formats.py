"""Tariff dates and times (checkdateformat) -- roadmap Phase 11.

Pins how the start/end of a tariff list and the ends of a time range are
read: "24:00" becomes 23:59, a date may be written dd.mm or dd/mm, with or
without its own year, and a date that cannot be read comes back as 0 --
which today stops the price lookup with AttributeError (finding F1, PR #11).
When F1 is fixed (PR #11 returns None instead of 0), the AttributeError
tests and the two "returns_0" tests below go red; update them then.
"""
from datetime import datetime

import pytest

from .tariff_support import entry, price, tlist


# --- checkdateformat on its own --------------------------------------------

@pytest.mark.parametrize("datestring, timestring, expected", [
    # dd.mm -- the year is the one passed in
    ("14.01", "07:30", datetime(2026, 1, 14, 7, 30)),
    # dd.mm.yyyy -- the date's own year wins over the one passed in
    ("14.01.2025", "07:30", datetime(2025, 1, 14, 7, 30)),
    # dd/mm -- the year is the one passed in
    ("14/01", "07:30", datetime(2026, 1, 14, 7, 30)),
    # dd/mm/yyyy -- the date's own year wins
    ("14/01/2027", "07:30", datetime(2027, 1, 14, 7, 30)),
])
def test_accepted_date_forms(linopt, datestring, timestring, expected):
    assert linopt.checkdateformat(datestring, timestring, 2026) == expected


@pytest.mark.parametrize("datestring", ["14.01", "14.01.2026", "14/01", "14/01/2026"])
def test_24_00_is_read_as_23_59_of_the_same_day(linopt, datestring):
    assert linopt.checkdateformat(datestring, "24:00", 2026) == datetime(2026, 1, 14, 23, 59)


def test_00_00_is_the_start_of_the_day(linopt):
    assert linopt.checkdateformat("14.01", "00:00", 2026) == datetime(2026, 1, 14, 0, 0)


@pytest.mark.parametrize("datestring, timestring", [
    ("31.02", "00:00"),      # no such day
    ("bogus", "00:00"),
    ("14.01", "25:00"),      # no such hour
    ("14-01", "00:00"),      # dash is not an accepted separator
    ("", "00:00"),
])
def test_unreadable_date_or_time_returns_0(linopt, datestring, timestring):
    assert linopt.checkdateformat(datestring, timestring, 2026) == 0


def test_none_date_returns_0(linopt):
    assert linopt.checkdateformat(None, "00:00", 2026) == 0


# --- what the price lookup does with these forms ---------------------------

DAY = [entry("HT", "0.30", weekday=["00:00-24:00"])]
WED_2026 = datetime(2026, 1, 14, 12, 0)


@pytest.mark.parametrize("start, end", [
    ("01.01", "31.12"),
    ("01/01", "31/12"),
    ("01.01.2026", "31.12.2026"),
    ("01/01/2026", "31/12/2026"),
])
def test_season_in_any_accepted_form_is_priced(linopt, start, end):
    category = {"tariflists": [tlist(DAY, start=start, end=end)]}
    assert price(linopt, "grid", category, WED_2026) == 0.30


def test_season_with_its_own_past_year_is_not_priced_this_year(linopt):
    category = {"tariflists": [tlist(DAY, start="01.01.2025", end="31.12.2025")]}
    assert price(linopt, "grid", category, WED_2026) == 0.0


def test_season_ending_on_the_queried_day_is_priced_until_23_59(linopt):
    category = {"tariflists": [tlist(DAY, start="01.01", end="14.01")]}
    assert price(linopt, "grid", category, datetime(2026, 1, 14, 23, 59)) == 0.30
    assert price(linopt, "grid", category, datetime(2026, 1, 15, 0, 1)) == 0.0


def test_season_starting_on_the_queried_day_is_priced_from_00_00(linopt):
    category = {"tariflists": [tlist(DAY, start="14.01", end="31.12")]}
    assert price(linopt, "grid", category, datetime(2026, 1, 14, 0, 0)) == 0.30
    assert price(linopt, "grid", category, datetime(2026, 1, 13, 23, 59)) == 0.0


def test_time_range_ending_at_24_00_covers_23_59(linopt):
    category = {"tariflists": [tlist([entry("NT", "0.20", weekday=["20:00-24:00"])])]}
    assert price(linopt, "grid", category, datetime(2026, 1, 14, 23, 59)) == 0.20


# --- unreadable dates in the tariff list: F1 --------------------------------

@pytest.mark.parametrize("start, end", [
    ("bogus", "31.12"),       # unreadable start
    ("01.01", "bogus"),       # unreadable end
    ("31.02", "31.12"),       # start on a day that does not exist
])
def test_unreadable_season_date_stops_the_lookup_with_attributeerror(linopt, start, end):
    category = {"tariflists": [tlist(DAY, start=start, end=end)]}
    with pytest.raises(AttributeError, match="'int' object has no attribute 'timestamp'"):
        price(linopt, "grid", category, WED_2026)


def test_unreadable_time_range_stops_the_lookup_with_attributeerror(linopt):
    category = {"tariflists": [tlist([entry("HT", "0.30", weekday=["25:00-26:00"])])]}
    with pytest.raises(AttributeError, match="'int' object has no attribute 'timestamp'"):
        price(linopt, "grid", category, WED_2026)


def test_unreadable_date_in_an_unselected_list_does_no_harm(linopt):
    category = {"tariflists": [
        tlist(DAY, name="Other", start="bogus", end="bogus"),
        tlist(DAY, name="Std"),
    ]}
    assert price(linopt, "grid", category, WED_2026) == 0.30
