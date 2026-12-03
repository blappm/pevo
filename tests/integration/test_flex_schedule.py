"""Flex-device scheduling -- roadmap Phase 4.

After the battery plan is solved, optimize_system_schedule() places the flex
device (e.g. a wallbox): either a fixed number of hours per calendar day in
the cheapest export-price slots that have enough PV surplus, or -- with
flex_hours = -1 -- whatever PV surplus is left after battery charging in
every slot at or below the price threshold.

Unless a test says otherwise the battery starts full, so the solver does not
charge and the surplus is simply PV minus load.
"""
import pytest

FULL = dict(current_soc_pct=100.0)


def flex(schedule):
    return [e["flex_kw"] for e in schedule]


def on(schedule):
    """Indices of the steps the flex device runs in."""
    return [e["step"] for e in schedule if e["flex_kw"] > 0]


def day_prices(day1, day2=None, rest=0.03):
    """48 hourly sell prices; day1/day2 map hour -> price, others get `rest`."""
    prices = [rest] * 48
    for h, p in day1.items():
        prices[h] = p
    for h, p in (day2 or {}).items():
        prices[24 + h] = p
    return prices


# --- fixed number of hours ---------------------------------------------------

def test_fixed_hours_go_to_the_cheapest_slots_of_each_day(plan):
    sell = day_prices({10: -0.02, 14: -0.01, 20: 0.0, 3: 0.01},
                      {5: -0.05, 6: 0.0, 7: 0.005, 8: 0.02})
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=2.0, flex_hours=3,
             flex_price_threshold=0.02, **FULL)
    assert on(s) == [10, 14, 20, 24 + 5, 24 + 6, 24 + 7]
    assert all(f == 2.0 for f in flex(s) if f > 0)


def test_slots_without_enough_surplus_are_never_chosen(plan):
    pv = [5.0] * 48
    for h in (10, 14):
        pv[h] = 2.5          # surplus 1.5 kW < flex_kw 2.0
    sell = day_prices({10: -0.05, 14: -0.04, 20: 0.0, 21: 0.0})
    s = plan(pv=pv, load=1.0, sell=sell, flex_kw=2.0, flex_hours=2,
             flex_price_threshold=0.0, **FULL)
    assert [t for t in on(s) if t < 24] == [20, 21]


def test_hours_already_run_are_deducted_from_day_one_only(plan):
    sell = day_prices({1: -0.03, 2: -0.02, 3: -0.01},
                      {1: -0.03, 2: -0.02, 3: -0.01})
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=2.0, flex_hours=3,
             flex_already_run=2, flex_price_threshold=0.0, **FULL)
    assert on(s) == [1, 25, 26, 27]


def test_nothing_on_day_one_when_the_hours_have_already_run(plan):
    sell = day_prices({1: -0.03, 2: -0.02}, {1: -0.03, 2: -0.02})
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=2.0, flex_hours=2,
             flex_already_run=5, flex_price_threshold=0.0, **FULL)
    assert on(s) == [25, 26]


def test_days_follow_the_calendar_from_the_start_hour(plan):
    # Starting at 18:00, day 1 is the 6 steps to midnight, day 2 the next 24;
    # the last 18 steps (the day after) get no flex at all.
    sell = [0.03] * 48
    for t in (2, 4, 10, 20, 40, 45):
        sell[t] = -0.02
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=2.0, flex_hours=2,
             flex_price_threshold=0.0, start_step_of_day=18, **FULL)
    assert on(s) == [2, 4, 10, 20]


def test_too_few_cheap_slots_fall_back_to_the_cheapest_slots_at_any_price(plan):
    sell = day_prices({7: -0.01, 9: 0.04, 11: 0.05, 12: 0.06}, rest=0.08)
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=2.0, flex_hours=3,
             flex_price_threshold=0.0, **FULL)
    assert [t for t in on(s) if t < 24] == [7, 9, 11]


def test_fallback_still_needs_enough_surplus(plan):
    pv = [5.0] * 48
    pv[9] = 1.5              # cheap but surplus 0.5 kW < flex_kw
    sell = day_prices({7: -0.01, 9: 0.04, 11: 0.05, 12: 0.06}, rest=0.08)
    s = plan(pv=pv, load=1.0, sell=sell, flex_kw=2.0, flex_hours=3,
             flex_price_threshold=0.0, **FULL)
    assert [t for t in on(s) if t < 24] == [7, 11, 12]


def test_quarter_hour_resolution_uses_four_slots_per_hour(plan):
    sell = [0.03] * 192
    for t in (40, 41, 42, 43, 44, 45, 46, 47, 48, 49):
        sell[t] = -0.01 * (1 + t % 3)
    s = plan(step_minutes=15, pv=5.0, load=1.0, sell=sell, flex_kw=2.0,
             flex_hours=2, flex_price_threshold=0.0, **FULL)
    day1 = [t for t in on(s) if t < 96]
    assert len(day1) == 8
    assert set(day1) <= set(range(40, 50))
    assert len([t for t in on(s) if t >= 96]) == 8   # fallback on day 2


def test_half_hour_target_at_quarter_hours_is_two_slots(plan):
    sell = [-0.01] * 192
    s = plan(step_minutes=15, pv=5.0, load=1.0, sell=sell, flex_kw=2.0,
             flex_hours=0.5, flex_price_threshold=0.0, **FULL)
    assert on(s) == [0, 1, 96, 97]


# --- flex_hours = -1: all leftover surplus below the threshold --------------

def test_surplus_mode_runs_only_at_or_below_the_threshold(plan):
    sell = day_prices({8: 0.02, 9: 0.0205, 10: 0.021, 11: 0.022, 12: -0.01})
    s = plan(pv=5.0, load=1.0, sell=sell, flex_kw=99.0, flex_hours=-1,
             flex_price_threshold=0.02, **FULL)
    # threshold 0.02 is widened by 0.001, so 0.021 still counts, 0.022 not
    assert [t for t in on(s) if t < 24] == [8, 9, 10, 12]
    assert flex(s)[8] == pytest.approx(4.0)


def test_surplus_mode_is_capped_at_flex_kw(plan):
    s = plan(pv=5.0, load=1.0, sell=0.0, flex_kw=2.5, flex_hours=-1, **FULL)
    assert flex(s) == [2.5] * 48


def test_surplus_mode_with_zero_threshold_needs_a_price_at_or_below_zero(plan):
    sell = day_prices({4: 0.0, 5: -0.01, 6: 0.0005})
    s = plan(pv=5.0, load=1.0, sell=sell, flex_hours=-1,
             flex_price_threshold=0.0, **FULL)
    assert [t for t in on(s) if t < 24] == [4, 5]


CHARGING = dict(capacity_kwh=10.0, current_soc_pct=10.0, max_charge_kw=2.0,
                pv=[5.0] * 6 + [0.0] * 42, load=[1.0] * 48,
                buy=0.40, sell=0.0, flex_kw=99.0, flex_hours=-1)


@pytest.mark.parametrize("battype, eff", [("DC", 0.95), ("AC", 0.95)])
def test_surplus_mode_leaves_out_what_the_battery_charges(plan, battype, eff):
    s = plan(battype=battype, eff=eff, **CHARGING)
    charging = [e for e in s if e["charge_kw"] > 0]
    assert charging, "scenario must make the battery charge"
    for e in s[:6]:
        drawn = e["charge_kw"] if battype == "DC" else e["charge_kw"] / eff
        assert e["flex_kw"] == pytest.approx(max(0.0, 4.0 - drawn), abs=0.011)


def test_surplus_mode_ac_battery_draws_more_than_its_charge(plan):
    dc = plan(battype="DC", **CHARGING)
    ac = plan(battype="AC", **CHARGING)
    t = next(i for i, e in enumerate(ac) if e["charge_kw"] > 0)
    assert ac[t]["flex_kw"] == pytest.approx(4.0 - ac[t]["charge_kw"] / 0.95, abs=0.011)
    assert ac[t]["flex_kw"] < 4.0 - ac[t]["charge_kw"]
    assert dc[t]["flex_kw"] == pytest.approx(4.0 - dc[t]["charge_kw"], abs=0.011)
