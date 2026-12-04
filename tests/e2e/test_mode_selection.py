"""Market vs self-consumption mode per half-day -- roadmap Phase 9.

Runs linopt-battery.py as a separate process with export prices from a
tariff YAML.  Each step of the JSON plan carries ``debug_mode``: "FALL 1"
is market trading, "FALL 2" self-consumption.  Plans are compared as a
string, one letter per hour: M (market) or S (self-consumption).

14.01.2026 is a Wednesday; yesterday is 13.01, tomorrow 15.01.  An 08:00
run covers today 08-11 (steps 0-3), today 12-23 (4-15), tomorrow 00-11
(16-27), tomorrow 12-23 (28-39) and the day after 00-07 (40-47).  A 14:00
run covers today 14-23 (0-9), tomorrow 00-11 (10-21), tomorrow 12-23
(22-33) and the day after 00-13 (34-47).

Default efficiency 95 % and amortisation 0.04 CHF/kWh: a day with export
prices 0.05 / 0.30 is worth trading, a flat 0.08 day is not.
"""
import pytest

from e2e_support import entry, tariffs

DAY = "14.01.2026"
SPREAD = [entry("NIGHT", "0.05", ["00:00-11:59"]), entry("DAY", "0.30", ["12:00-24:00"])]
FLAT = [entry("FLAT", "0.08")]


def tariff_list(entries, start, end, **extra):
    return {"name": "Std", "start": start, "end": end, **extra,
            "tarifentries": {f"e{i}": e for i, e in enumerate(entries)}}


def export_by_day(days=None, default=SPREAD):
    """Export prices per day ("dd.mm" -> entries); other days get ``default``."""
    lists = [tariff_list(es, d, d) for d, es in (days or {}).items()]
    lists.append(tariff_list(default, "01.01", "31.12"))
    return {"selectedtarif": "Std", "tariflists": lists}


def modes(plan):
    return "".join("M" if e["debug_mode"].startswith("FALL 1") else
                   "S" if e["debug_mode"].startswith("FALL 2") else "?"
                   for e in plan)


def plan_modes(run, export, hour, *args):
    r = run("--date", f"{DAY}:{hour}", "--current-soc", "50", "--json-output", *args,
            tariff_doc=tariffs(export=export))
    return modes(r.plan)


# --- the daily spread decides ------------------------------------------------

def test_days_worth_trading_are_planned_as_market_throughout(run):
    assert plan_modes(run, export_by_day(), "08:00") == "M" * 48


def test_a_flat_tomorrow_switches_tomorrow_and_the_day_after_to_self_consumption(run):
    got = plan_modes(run, export_by_day({"15.01": FLAT}), "08:00")
    assert got == "M" * 16 + "S" * 32


def test_a_flat_yesterday_switches_only_this_morning_to_self_consumption(run):
    got = plan_modes(run, export_by_day({"13.01": FLAT}), "08:00")
    assert got == "S" * 4 + "M" * 44


def test_a_flat_today_switches_today_to_self_consumption(run):
    # Pinned as is: this morning is self-consumption because yesterday's
    # evening revenue is read from *today's* prices (PR #8 changes this:
    # with yesterday's own 0.30 this morning would become market).
    got = plan_modes(run, export_by_day({"14.01": FLAT}), "08:00")
    assert got == "S" * 16 + "M" * 32


# Tomorrow 0.05 / 0.12: spread 0.07 is enough at amortisation 0.04, not at 0.07.
SMALL_SPREAD = [entry("NIGHT", "0.05", ["00:00-11:59"]), entry("DAY", "0.12", ["12:00-24:00"])]


@pytest.mark.parametrize("extra, tomorrow", [
    ((), "M"),
    (("--amortization-cost", "0.07"), "S"),
    (("--min-profit-margin", "0.07"), "S"),
    (("--efficiency", "75"), "S"),
])
def test_spread_must_cover_losses_and_amortisation(run, extra, tomorrow):
    got = plan_modes(run, export_by_day({"15.01": SMALL_SPREAD}), "08:00", *extra)
    assert got == "M" * 16 + tomorrow * 32


def test_spread_that_covers_losses_but_not_the_margin_is_self_consumption(run):
    # 0.01 / 0.052: passes the rough loss check, but 0.052 * 0.95 - 0.01 is
    # 0.0394, just under the 0.04 amortisation -- the finer check decides.
    narrow = [entry("NIGHT", "0.01", ["00:00-11:59"]), entry("DAY", "0.052", ["12:00-24:00"])]
    got = plan_modes(run, export_by_day({"15.01": narrow}), "08:00")
    assert got == "M" * 16 + "S" * 32


# --- --selfconsumption-only --------------------------------------------------

@pytest.mark.parametrize("hour", ["08:00", "14:00"])
def test_selfconsumption_only_forces_every_step_to_fall_2(run, hour):
    got = plan_modes(run, export_by_day(), hour, "--selfconsumption-only")
    assert got == "S" * 48


def test_without_selfconsumption_only_the_same_days_trade(run):
    assert plan_modes(run, export_by_day(), "14:00") == "M" * 48


# --- morning run vs afternoon run --------------------------------------------

def test_afternoon_run_maps_a_flat_today_to_today_and_tomorrow_morning(run):
    got = plan_modes(run, export_by_day({"14.01": FLAT}), "14:00")
    assert got == "S" * 10 + "S" * 12 + "M" * 26


def test_afternoon_run_with_a_flat_tomorrow_switches_only_tomorrow_morning(run):
    # F7, pinned as is: a morning run switches tomorrow and the day after
    # (see above); an afternoon run leaves tomorrow 12-23 and the day after
    # in market mode.
    got = plan_modes(run, export_by_day({"15.01": FLAT}), "14:00")
    assert got == "M" * 10 + "S" * 12 + "M" * 12 + "M" * 14


# --- no export prices for tomorrow -------------------------------------------

EXPORT_ENDS_TODAY = {"selectedtarif": "Std",
                     "tariflists": [tariff_list(SPREAD, "01.01", "14.01")]}


def test_missing_tomorrow_prices_after_delivery_hour_force_self_consumption(run):
    got = plan_modes(run, EXPORT_ENDS_TODAY, "20:00")
    # today 20-23 still trades; all of tomorrow and the day after are forced
    assert got == "M" * 4 + "S" * 44


def test_missing_tomorrow_prices_after_a_custom_delivery_hour(run):
    got = plan_modes(run, EXPORT_ENDS_TODAY, "16:00", "--pdeliveryhour", "15")
    assert got == "M" * 8 + "S" * 40


def test_missing_tomorrow_prices_before_delivery_hour_trade_on_mirrored_prices(run):
    assert plan_modes(run, EXPORT_ENDS_TODAY, "10:00") == "M" * 48
    assert plan_modes(run, EXPORT_ENDS_TODAY, "16:00") == "M" * 48


# --- --is-holiday ------------------------------------------------------------

# On a holiday the whole day costs 0.08 (flat); otherwise 0.05 / 0.30.
HOLIDAY_EXPORT = {"selectedtarif": "Std", "tariflists": [tariff_list(
    SPREAD + [entry("HOL", "0.08", [])], "01.01", "31.12", holidaystarif="HOL")]}


def opmode_line(out, name):
    return next(line for line in out.splitlines() if line.strip().startswith(name))


def test_is_holiday_reaches_the_prices_but_not_todays_min_max(run):
    # F3, pinned as is.
    r = run("--date", f"{DAY}:08:00", "--current-soc", "50", "--json-output",
            "-O", "--is-holiday", tariff_doc=tariffs(export=HOLIDAY_EXPORT))
    plan = r.plan
    assert all(e["sell_p"] == pytest.approx(0.08) for e in plan)
    assert "[Gestern: Min=0.050, Max=0.300]" in opmode_line(r.out, "selfc_yesterday_evening")
    assert "[Heute:   Min=0.050, Max=0.300]" in opmode_line(r.out, "selfc_today_evening")
    assert "[Morgen:  Min=0.080, Max=0.080]" in opmode_line(r.out, "selfc_tomorrow_morning")
    # so this afternoon, flat at 0.08, is still planned as market trading
    assert modes(plan) == "S" * 4 + "M" * 12 + "S" * 32


def test_without_is_holiday_the_weekday_prices_are_used(run):
    r = run("--date", f"{DAY}:08:00", "--current-soc", "50", "--json-output",
            "-O", tariff_doc=tariffs(export=HOLIDAY_EXPORT))
    assert r.plan[0]["sell_p"] == pytest.approx(0.05)
    assert r.plan[4]["sell_p"] == pytest.approx(0.30)
    assert "[Morgen:  Min=0.050, Max=0.300]" in opmode_line(r.out, "selfc_tomorrow_morning")
    assert modes(r.plan) == "M" * 48
