"""Optimiser guarantees that hold before and after the open fixes -- roadmap Phase 6.

These run the full 48 h optimisation (optimize_system_schedule) with a DC
battery and check properties of the plan it returns: the battery level stays
inside the min/max band, the battery never charges and discharges in the same
step, self-consumption mode exports no more than the PV surplus, negative
export prices show up as curtailment instead of a sale, grid purchase respects
the peak-shaving limit, 15-minute plans move the battery by a quarter of the
hourly energy, and an unsolvable setup gives an empty plan.

The battery level is recomputed from the planned charge/discharge power
(DC: level += (charge - discharge) * step length), because the displayed
``soc_kwh`` is clipped to the maximum and would hide an overcharge.
"""
import pytest

DAY_PV = [0] * 7 + [1, 2, 4, 6, 7, 7, 6, 4, 2, 1] + [0] * 7   # 24 hourly values
PV_48H = DAY_PV + DAY_PV

MARKET = dict(selfc_yesterday_evening=False, selfc_today_morning=False,
              selfc_today_evening=False, selfc_tomorrow_morning=False,
              selfc_tomorrow_evening=False, selfc_overtomorrow_morning=False)


def battery_levels(schedule, start_kwh, step_hours=1.0):
    """Battery level after each step, from the planned DC charge/discharge."""
    level, levels = start_kwh, []
    for e in schedule:
        level += (e["charge_kw"] - e["discharge_kw"]) * step_hours
        levels.append(level)
    return levels


def surplus(e):
    return max(0.0, e["pv_kw"] - e["load_kw"])


# --- battery level band -------------------------------------------------------

def test_battery_level_stays_between_min_and_max_soc(plan):
    # 10 kWh, start 5 kWh, band 2..9 kWh: the night empties it to the minimum,
    # the sunny midday fills it to the maximum.
    s = plan(pv=PV_48H, load=1.0, current_soc_pct=50.0,
             min_soc_pct=20.0, max_soc_pct=90.0)
    levels = battery_levels(s, 5.0)
    assert all(2.0 - 0.05 <= lv <= 9.0 + 0.05 for lv in levels), levels
    assert min(levels) == pytest.approx(2.0, abs=0.05)
    assert max(levels) == pytest.approx(9.0, abs=0.05)


# --- no charging and discharging at once ---------------------------------------

@pytest.mark.parametrize("eff, sell", [(0.99, 0.05), (1.0, 0.10)])
def test_battery_never_charges_and_discharges_in_the_same_step(plan, eff, sell):
    # Market mode with a near-lossless battery: charging and discharging both
    # carry a small "do it early" bonus, so without the either/or rule the
    # solver would happily do both at once around midday.
    s = plan(pv=PV_48H, load=1.0, sell=sell, eff=eff, current_soc_pct=50.0,
             **MARKET)
    both = [e["step"] for e in s if e["charge_kw"] > 0 and e["discharge_kw"] > 0]
    assert both == []
    assert any(e["charge_kw"] > 0 for e in s)
    assert any(e["discharge_kw"] > 0 for e in s)


# --- self-consumption export limit ---------------------------------------------

def test_self_consumption_does_not_export_battery_energy(plan):
    # PV covers 0.9 of the 1 kW load all day, the battery is full and holds
    # more than the 48 h gap needs.  Discharging is slightly rewarded, so the
    # spare energy would be sold if the battery were allowed to feed the grid;
    # self-consumption mode covers only the 0.1 kW gap and sells nothing.
    s = plan(pv=0.9, load=1.0, buy=0.30, sell=0.10, current_soc_pct=100.0)
    assert sum(e["grid_sell_kw"] for e in s) == 0.0
    assert all(e["discharge_kw"] == pytest.approx(0.1 / 0.95, abs=0.01)
               for e in s)


def test_self_consumption_never_sells_more_than_the_pv_surplus(plan):
    # Grid power with a negative price at night (02-03h) and at noon (11-12h)
    # makes buying-to-resell attractive; self-consumption mode must still sell
    # only what the PV produces beyond the house load.
    buy = [0.30] * 48
    for h in (2, 3, 11, 12):
        buy[h] = -0.02
    s = plan(pv=PV_48H, load=1.0, buy=buy, sell=0.10, current_soc_pct=100.0)
    over = [(e["step"], e["grid_sell_kw"]) for e in s
            if e["grid_sell_kw"] > surplus(e) + 0.01]
    assert over == []
    assert [s[h]["grid_sell_kw"] for h in (2, 3, 11, 12)] == [0.0, 0.0, 6.0, 6.0]


# --- negative export prices ------------------------------------------------------

def _negative_noon(plan, premium):
    sell = [0.10] * 48
    for h in (9, 10, 11, 12):
        sell[h] = -0.03
    return plan(pv=PV_48H, load=1.0, sell=sell, current_soc_pct=60.0,
                market_premium=premium)


def test_negative_export_price_shows_curtailment_not_a_sale(plan):
    s = _negative_noon(plan, premium=0.0)
    # 11h: 7 kW PV - 1 kW load - 1 kW still charging = 5 kW curtailed;
    # 12h: battery full, 6 kW curtailed.
    assert [(s[h]["grid_sell_kw"], s[h]["curtailment_kw"]) for h in (11, 12)] \
        == [(0.0, 5.0), (0.0, 6.0)]
    assert all(s[h]["grid_sell_kw"] == 0.0 and s[h]["grid_buy_kw"] == 0.0
               for h in (9, 10, 11, 12))


def test_market_premium_that_brings_the_price_to_exactly_zero_still_curtails(plan):
    s = _negative_noon(plan, premium=0.03)          # -0.03 + 0.03 = 0
    assert [(s[h]["grid_sell_kw"], s[h]["curtailment_kw"]) for h in (11, 12)] \
        == [(0.0, 5.0), (0.0, 6.0)]


def test_market_premium_that_makes_the_price_positive_shows_a_sale(plan):
    s = _negative_noon(plan, premium=0.04)          # -0.03 + 0.04 = +0.01
    assert [(s[h]["grid_sell_kw"], s[h]["curtailment_kw"]) for h in (11, 12)] \
        == [(5.0, 0.0), (6.0, 0.0)]


# --- peak shaving ----------------------------------------------------------------

def test_grid_purchase_never_exceeds_the_peak_shaving_limit(plan):
    # Six hours of 4 kW load at 06-11h, 0.5 kW otherwise, no PV.  With a 3 kW
    # limit the battery must keep enough energy to cover 1 kW in each of them.
    load = [0.5] * 48
    for h in range(6, 12):
        load[h] = 4.0
    s = plan(pv=0.0, load=load, current_soc_pct=100.0, peak_shaving_kw=3.0)
    assert max(e["grid_buy_kw"] for e in s) <= 3.0
    assert [s[h]["grid_buy_kw"] for h in range(6, 12)] == [3.0] * 6
    assert all(s[h]["discharge_kw"] == pytest.approx(1.0 / 0.95, abs=0.01)
               for h in range(6, 12))


# --- 15-minute resolution --------------------------------------------------------

def test_quarter_hour_plan_has_192_steps_and_moves_a_quarter_of_the_energy(plan):
    pv = [x for x in PV_48H for _ in range(4)]
    s = plan(step_minutes=15, pv=pv, load=1.0, current_soc_pct=20.0)
    assert len(s) == 192
    assert [e["hour"] for e in s[:8]] == [0, 0, 0, 0, 1, 1, 1, 1]
    assert s[-1]["hour"] == 47

    # Each step moves the displayed level by a quarter of its power (checked
    # below the 10 kWh maximum, where the display clips).
    prev = 2.0
    for e in s:
        if e["soc_kwh"] < 9.99:
            assert e["soc_kwh"] - prev == pytest.approx(
                (e["charge_kw"] - e["discharge_kw"]) * 0.25, abs=0.02)
        prev = e["soc_kwh"]

    # Day 1 fills the battery from 2 kWh (after the night at the 1 kWh
    # minimum) to 10 kWh: 9 kWh of charge energy, i.e. 36 kW-quarter-hours.
    day1_charge_kwh = sum(e["charge_kw"] for e in s[:96]) * 0.25
    assert day1_charge_kwh == pytest.approx(9.0, abs=0.05)
    assert max(battery_levels(s, 2.0, 0.25)) == pytest.approx(10.0, abs=0.05)


# --- unsolvable setup ------------------------------------------------------------

def test_unsolvable_setup_returns_an_empty_plan(plan, capsys):
    # Battery above its maximum with nothing to discharge into: no feasible plan.
    s = plan(pv=0.0, load=0.0, current_soc_pct=100.0, max_soc_pct=50.0)
    assert s == []
    assert "OPTIMIERUNG FEHLGESCHLAGEN" in capsys.readouterr().out
