"""Market-mode limits and charge targets -- roadmap Phase 7.

These pin TODAY's behaviour of the 48 h optimiser (optimize_system_schedule)
in four places that open PRs change.  Each test that pins a known defect says
so; when the PR merges, that test goes red -- update it then, the red is the
signal:

- PR #2: in market mode the grid-sale limit ignores what the battery charges,
  so the same PV surplus is charged AND sold and the gap is bought.
- PR #5: market-mode discharge lock and the day-1 charge target split today
  from tomorrow at index 24 instead of at midnight.
- PR #6: a night load below ``min_discharge_trigger`` vanishes from the
  energy balance the solver sees.
- PR #9: the day-2 charge target is computed but not enforced (finding F4).
"""
import pytest

N = 48
EFF = 0.95

MARKET = dict(selfc_yesterday_evening=False, selfc_today_morning=False,
              selfc_today_evening=False, selfc_tomorrow_morning=False,
              selfc_tomorrow_evening=False, selfc_overtomorrow_morning=False)


def pv_block(first, last, kw=5.0):
    pv = [0.0] * N
    for t in range(first, last + 1):
        pv[t] = kw
    return pv


def spike(t, price, base=0.0):
    sell = [base] * N
    sell[t] = price
    return sell


# --- PR #2: market-mode grid-sale limit -----------------------------------------

def _market_sunny_noon(plan, battype):
    # 5 kW PV 10-14h, no load, empty battery, selling (0.20) pays more than
    # buying (0.10): buying to resell would be a free lunch.
    return plan(pv=pv_block(10, 14), buy=0.10, sell=0.20, current_soc_pct=0.0,
                min_soc_pct=0.0, amortization_cost=0.0, economic_threshold=0.0,
                battype=battype, **MARKET)


def _ac_charge(e, battype):
    return e["charge_kw"] if battype == "DC" else e["charge_kw"] / EFF


@pytest.mark.parametrize("battype", ["DC", "AC"])
def test_market_mode_today_charges_and_sells_the_same_pv_and_buys_the_gap(plan, battype):
    # Current behaviour, PR #2: the sale limit counts PV surplus plus battery
    # discharge but not battery charging, so a sunny step charges the battery
    # from the grid while selling the PV.  After PR #2 no step buys and sells
    # at once -- this test then goes red.
    s = _market_sunny_noon(plan, battype)
    both = [e for e in s if e["grid_buy_kw"] > 0.01 and e["grid_sell_kw"] > 0.01]
    assert both, "no step buys and sells at once any more (PR #2 merged?)"
    for e in both:
        assert e["charge_kw"] > 0 and e["discharge_kw"] == 0.0, e
        assert e["grid_sell_kw"] == pytest.approx(e["pv_kw"] - e["load_kw"], abs=0.02), e
        # What is charged comes from the grid, not from the sun.
        assert e["grid_buy_kw"] == pytest.approx(_ac_charge(e, battype), abs=0.02), e


def test_market_mode_dc_sells_more_than_pv_and_battery_produce(plan):
    # The same defect seen as an energy balance: in the steps that charge,
    # the sale exceeds PV minus what went into the battery.
    s = _market_sunny_noon(plan, "DC")
    over = [e["step"] for e in s
            if e["grid_sell_kw"] > max(0.0, e["pv_kw"] - e["load_kw"] - e["charge_kw"]
                                       - e["curtailment_kw"]
                                       + EFF * e["discharge_kw"]) + 0.02]
    assert len(over) >= 2
    assert all(10 <= t <= 14 for t in over)


# --- PR #5: day boundary in market mode ---------------------------------------------

@pytest.mark.parametrize("t, discharges", [(20, False), (23, False), (24, True)])
def test_market_discharge_lock_switches_to_tomorrows_price_at_index_24(plan, t, discharges):
    # Run at 18:00: t=20 is tomorrow 14:00, t=23 tomorrow 17:00, t=24 tomorrow
    # 18:00 -- all three are tomorrow afternoon.  Today's midday export price
    # 0.30 makes a 0.20 sale unprofitable, tomorrow's 0.0 makes it profitable.
    # Current behaviour, PR #5: the lock still uses today's price up to index
    # 23, so only t=24 discharges.  After PR #5 all three discharge.
    s = plan(buy=0.30, sell=spike(t, 0.20), start_step_of_day=18,
             current_soc_pct=100.0, min_export_today=0.30, min_export_tomorrow=0.0,
             **MARKET)
    e = s[t]
    if discharges:
        assert (e["discharge_kw"], e["grid_sell_kw"]) == (5.0, 4.75)
    else:
        assert (e["discharge_kw"], e["grid_sell_kw"]) == (0.0, 0.0)
    assert all(x["discharge_kw"] == 0.0 for x in s if x["step"] != t)


@pytest.mark.parametrize("tomorrow_spike, charged_kwh", [(True, 10.0), (False, 0.0)])
def test_todays_charge_target_counts_a_price_from_tomorrow_night(plan, tomorrow_spike,
                                                                  charged_kwh):
    # Run at 06:00: today is t=0..17.  PV 10-14h sells at 0.10; charging it
    # only pays if a later sale today earns more.  The 0.50 at t=20 (tomorrow
    # 02:00) is locked for discharge anyway (min_export_today=1.0).
    # Current behaviour, PR #5: today's target looks at t=0..23 and so counts
    # tomorrow's 02:00 price -- the battery is filled to 10 kWh for a sale
    # that never happens.  After PR #5 the spike no longer forces charging.
    sell = [0.0] * N
    for t in range(4, 9):
        sell[t] = 0.10
    if tomorrow_spike:
        sell[20] = 0.50
    s = plan(pv=pv_block(4, 8), buy=0.30, sell=sell, start_step_of_day=6,
             current_soc_pct=0.0, min_soc_pct=0.0, min_export_today=1.0, **MARKET)
    assert sum(e["charge_kw"] for e in s) == pytest.approx(charged_kwh, abs=0.05)
    assert s[20]["discharge_kw"] == 0.0
    assert s[8]["soc_kwh"] == pytest.approx(charged_kwh, abs=0.05)


# --- PR #6: small night loads in market mode ------------------------------------------

@pytest.mark.parametrize("trigger, grid_buy", [(0.0, 0.3), (0.5, 0.0)])
def test_small_night_load_below_discharge_trigger_drops_out_of_the_balance(plan, trigger,
                                                                          grid_buy):
    # 0.3 kW house load all night, one lucrative sale at t=20, full battery.
    # Without a trigger the house load is bought while 4.75 kW is sold.
    # Current behaviour, PR #6: with a 0.5 kW trigger the 0.3 kW load is
    # removed from the solver's balance -- the same 4.75 kW is sold and the
    # load is supplied by nobody (buy 0).  After PR #6 the trigger=0.5 case
    # buys the 0.3 kW like the trigger=0 case.
    s = plan(buy=0.30, sell=spike(20, 0.50), load=0.3, current_soc_pct=100.0,
             min_discharge_trigger=trigger, **MARKET)
    e = s[20]
    assert (e["discharge_kw"], e["grid_sell_kw"], e["grid_buy_kw"]) == (5.0, 4.75, grid_buy)
    supply = e["pv_kw"] + EFF * e["discharge_kw"] + e["grid_buy_kw"]
    demand = e["load_kw"] + e["grid_sell_kw"]
    assert supply - demand == pytest.approx(grid_buy - 0.3, abs=0.01)


def test_small_night_load_alone_does_not_discharge_the_battery(plan):
    # The trigger's intended job, which holds before and after PR #6: outside
    # the lucrative step the 0.3 kW load comes from the grid.
    s = plan(buy=0.30, sell=spike(20, 0.50), load=0.3, current_soc_pct=100.0,
             min_discharge_trigger=0.5, **MARKET)
    others = [e for e in s if e["step"] != 20]
    assert all(e["discharge_kw"] == 0.0 for e in others)
    assert all(e["grid_buy_kw"] == 0.3 for e in others)


# --- PR #9: charge targets per day (F4) -------------------------------------------------

@pytest.mark.parametrize("first, last, soc_after", [(10, 14, 10.0), (34, 38, 1.0)])
def test_charge_target_fills_the_battery_on_day_1_but_not_on_day_2(plan, first, last,
                                                                   soc_after):
    # Self-consumption, no load: charging only costs the export price, so the
    # solver charges only where the day's charge target forces it.  Same 5 h
    # of 5 kW PV on day 1 (10-14h) and day 2 (34-38h), battery at its 1 kWh
    # minimum.
    # Current behaviour, PR #9 / F4: day 1 is filled to 10 kWh by its last
    # surplus hour, day 2 stays at 1 kWh because its target is computed but
    # not enforced.  After PR #9 day 2 also reaches 10 kWh.
    s = plan(pv=pv_block(first, last), buy=0.30, sell=0.20,
             current_soc_pct=10.0, min_soc_pct=10.0)
    assert s[last]["soc_kwh"] == pytest.approx(soc_after, abs=0.05)
    sold = sum(s[t]["grid_sell_kw"] for t in range(first, last + 1))
    assert sold == pytest.approx(25.0 - (soc_after - 1.0), abs=0.1)
