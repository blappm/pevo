"""AC battery and installations without a battery -- roadmap Phase 8.

These pin TODAY's behaviour of the 48 h optimiser (optimize_system_schedule)
in three places that open PRs change.  When a PR merges, its tests here go
red -- update them then, the red is the signal:

- PR #3: an AC battery's discharge loss is counted twice -- the battery level
  drops by discharge/eff while only eff*discharge reaches the house, so a
  full 10 kWh battery delivers only 9 kWh of discharge.
- PR #4: the "charge only from PV" limit caps the battery-side charge power,
  but an AC battery draws charge/eff at the grid connection; the difference
  is bought from the grid.
- PR #7 (merged): a capacity of 0 (PV without battery) crashed with
  ZeroDivisionError; it now gives a plan without battery use.

The DC cases are controls: they behave the same before and after the PRs.
"""
import pytest

N = 48
EFF = 0.9

MARKET = dict(selfc_yesterday_evening=False, selfc_today_morning=False,
              selfc_today_evening=False, selfc_tomorrow_morning=False,
              selfc_tomorrow_evening=False, selfc_overtomorrow_morning=False)


# --- PR #3: AC discharge loss ---------------------------------------------------------

def _sell_full_battery(plan, battype):
    # Full 10 kWh battery, no PV, minimum 0 %, 0.50 sale price 18-22h in
    # market mode: the whole content is worth selling.
    sell = [0.0] * N
    for t in range(18, 23):
        sell[t] = 0.50
    return plan(buy=0.30, sell=sell, battype=battype, eff=EFF,
                current_soc_pct=100.0, min_soc_pct=0.0, **MARKET)


@pytest.mark.parametrize("battype, discharged_kwh", [("DC", 10.0), ("AC", 9.0)])
def test_full_battery_discharge_dc_10_kwh_ac_only_9_kwh(plan, battype, discharged_kwh):
    # Current behaviour, PR #3: AC subtracts discharge/eff from the battery,
    # so 10 kWh of content covers only 9 kWh of discharge.  After PR #3 AC
    # also discharges 10 kWh.
    s = _sell_full_battery(plan, battype)
    assert sum(e["discharge_kw"] for e in s) == pytest.approx(discharged_kwh, abs=0.05)
    assert sum(e["grid_sell_kw"] for e in s) == pytest.approx(discharged_kwh * EFF, abs=0.05)
    assert s[-1]["soc_kwh"] == 0.0


@pytest.mark.parametrize("battype, level_after_first_hour", [("DC", 5.0), ("AC", 4.44)])
def test_battery_level_forecast_drops_by_discharge_over_eff_for_ac(plan, battype,
                                                                   level_after_first_hour):
    # 5 kW discharge at 18h.  DC: level drops by 5 kWh.  Current behaviour,
    # PR #3: AC level drops by 5/0.9 = 5.56 kWh.  After PR #3 AC shows 5.0.
    s = _sell_full_battery(plan, battype)
    assert s[17]["soc_kwh"] == 10.0
    assert s[18]["discharge_kw"] == 5.0
    assert s[18]["soc_kwh"] == pytest.approx(level_after_first_hour, abs=0.01)


# --- PR #4: AC charging from the grid -----------------------------------------------------

def _two_sunny_hours(plan, battype, sell):
    # 4.5 kW PV at 10h and 11h, no load, empty battery.  Today's charge target
    # asks for as much as the PV surplus can charge (2 x 4.5 kWh).
    pv = [0.0] * N
    for t in (10, 11):
        pv[t] = 4.5
    return plan(pv=pv, buy=0.30, sell=sell, battype=battype, eff=EFF,
                current_soc_pct=0.0, min_soc_pct=0.0)


@pytest.mark.parametrize("battype, grid_buy", [("DC", 0.0), ("AC", 0.5)])
def test_ac_battery_buys_from_the_grid_to_charge_beyond_the_pv_surplus(plan, battype,
                                                                       grid_buy):
    # Current behaviour, PR #4: the AC battery charges 4.5 kW battery-side,
    # drawing 4.5/0.9 = 5.0 kW at the grid connection -- 0.5 kW more than the
    # PV gives, bought from the grid.  DC charges 4.5 kW straight from the PV.
    # After PR #4 the AC battery charges at most 4.05 kW and buys nothing.
    s = _two_sunny_hours(plan, battype, sell=0.05)
    for t in (10, 11):
        e = s[t]
        assert (e["charge_kw"], e["grid_buy_kw"], e["grid_sell_kw"]) == (4.5, grid_buy, 0.0)
    assert s[11]["soc_kwh"] == 9.0
    assert all(e["grid_buy_kw"] == 0.0 for e in s if e["step"] not in (10, 11))


@pytest.mark.parametrize("sell, shown_grid_buy", [(-0.20, 0.0), (0.0, 0.0), (0.001, 0.5)])
def test_ac_grid_charge_is_hidden_when_the_export_price_is_zero_or_negative(plan, sell,
                                                                           shown_grid_buy):
    # Same AC draw of 5.0 kW from 4.5 kW PV.  With an export price of 0 or
    # below, the plan blanks the grid purchase, so the 0.5 kW bought is not
    # visible; just above 0 it shows.
    s = _two_sunny_hours(plan, "AC", sell=sell)
    for t in (10, 11):
        e = s[t]
        assert e["charge_kw"] == 4.5
        assert e["charge_kw"] / EFF > e["pv_kw"] - e["load_kw"] + 0.4
        assert e["grid_buy_kw"] == shown_grid_buy


# --- PR #7: no battery ------------------------------------------------------------------

def test_zero_capacity_gives_a_plan_without_battery_use(plan):
    # PV without battery (-c 0).  Before PR #7 the battery percentage for
    # the plan divided by the capacity and the run died with
    # ZeroDivisionError; now a 48-step plan with no battery use and 0 %.
    pv = [0.0] * N
    for t in range(10, 15):
        pv[t] = 3.0
    s = plan(capacity_kwh=0.0, pv=pv, load=1.0, buy=0.30, sell=0.05)
    assert len(s) == N
    for e in s:
        assert e["charge_kw"] == 0 and e["discharge_kw"] == 0
        assert e["expected_soc_pct"] == 0.0


def test_small_capacity_still_plans(plan):
    # Control next to the crash: any capacity above 0 gives a full plan.
    pv = [0.0] * N
    for t in range(10, 15):
        pv[t] = 3.0
    s = plan(capacity_kwh=0.1, pv=pv, load=1.0, buy=0.30, sell=0.05,
             current_soc_pct=0.0, min_soc_pct=0.0)
    assert len(s) == N
    # Recomputed from charge/discharge: the displayed soc_kwh is clipped to
    # the maximum and would hide an overcharge of the tiny battery.
    level, highest = 0.0, 0.0
    for e in s:
        level += e["charge_kw"] - e["discharge_kw"]
        highest = max(highest, level)
    assert highest <= 0.1 + 1e-6
