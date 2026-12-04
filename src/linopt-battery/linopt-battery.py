#!/usr/bin/python3.11
#
# Optimierungsprogramm um den finanziellen Ertrag
# bei der Einspeisung aus der Batterie zu maximieren.
#
# Copyright Martin Blapp
# Allmendstrasse 64
# 4612 Wangen b. Olten
#

import argparse
import json
import sys
import syslog
import yaml
import os
import glob
import rrdtool
from datetime import datetime, time, timedelta
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint

syslog.openlog(ident="pevo-interface-optimizer", facility=syslog.LOG_USER)


def checkdateformat(datestring, timestring, currentyear):
    if (timestring == '24:00'): timestring = '23:59'
    mystring = f"{datestring}.{currentyear}:{timestring}"
    try: return datetime.strptime(mystring, '%d.%m.%Y:%H:%M')
    except (ValueError, TypeError): pass
    mystring = f"{datestring}:{timestring}"
    try: return datetime.strptime(mystring, '%d.%m.%Y:%H:%M')
    except (ValueError, TypeError): pass
    mystring = f"{datestring}/{currentyear}:{timestring}"
    try: return datetime.strptime(mystring, '%d/%m/%Y:%H:%M')
    except (ValueError, TypeError): pass
    mystring = f"{datestring}:{timestring}"
    try: return datetime.strptime(mystring, '%d/%m/%Y:%H:%M')
    except (ValueError, TypeError): return None
class TarifFehler(ValueError):
    """Ein Wert in tarifs.yaml ist nicht lesbar."""


def _tarifdatum(tarif_obj, key, timestring, currentyear, kat_name):
    """start/end einer Tarifliste als Unix-Zeit; leer oder fehlend heisst keine Grenze (0)."""
    value = tarif_obj.get(key)
    if value is None or str(value).strip() == "":
        return 0
    dt = checkdateformat(str(value).strip(), timestring, currentyear)
    if dt is None:
        raise TarifFehler(f"{kat_name} {tarif_obj['name']} {key}: {value!r} ist kein Datum")
    return int(dt.timestamp())


def _zeitbereich(timerange, monthday, currentyear, wo):
    """'HH:MM-HH:MM' als (Start, Ende) in Unix-Zeit am Tag monthday."""
    teile = str(timerange).split("-")
    zeiten = [checkdateformat(monthday, t.strip(), currentyear) for t in teile] if len(teile) == 2 else []
    if len(zeiten) != 2 or None in zeiten:
        raise TarifFehler(f"{wo}: {timerange!r} ist kein Zeitbereich")
    start, ende = (int(z.timestamp()) for z in zeiten)
    if ende < start: ende += 24 * 60 * 60
    return start, ende


def _tarifzahl(value, wo):
    try:
        return float(value)
    except (ValueError, TypeError):
        raise TarifFehler(f"{wo}: {value!r} ist keine Zahl") from None


def _zuschlag(kat_obj, key, kat_name):
    """fees/hkn einer Kategorie; leer oder fehlend heisst kein Zuschlag."""
    value = kat_obj.get(key)
    if value is None or str(value).strip() == "":
        return 0.0
    return _tarifzahl(str(value).strip(), f"{kat_name} {key}")


def get_aktueller_preis(kat_name, kat_keys, tarifs, config, now, monthday, currentyear, tarifday, ist_feiertag, mytime, DEBUGTARIF):
    kat_obj = tarifs.get(kat_name, {}) if isinstance(tarifs, dict) and isinstance(tarifs.get(kat_name), dict) else {}
    serif_lists = kat_obj.get('tariflists', [])
    if len(serif_lists) == 0: return 0.0
    basis_preis = None
    for tarif_obj in serif_lists:
        if not isinstance(tarif_obj, dict) or config['tarifs'][kat_keys['config_key']] != tarif_obj['name']: continue
        startdateutime = _tarifdatum(tarif_obj, 'start', "00:00", currentyear, kat_name)
        enddateutime = _tarifdatum(tarif_obj, 'end', "23:59", currentyear, kat_name)
        if startdateutime > enddateutime > 0: enddateutime = _tarifdatum(tarif_obj, 'end', "23:59", currentyear + 1, kat_name)
        if (startdateutime > 0 and now < startdateutime) or (enddateutime > 0 and now > enddateutime): continue
        tarifentries = tarif_obj.get('tarifentries', {})
        feiertags_tarifname = tarif_obj.get('holidaystarif', '-')
        if ist_feiertag and feiertags_tarifname != '-':
            for entry_key in tarifentries:
                entry = tarifentries[entry_key]
                if entry.get('tarif') == feiertags_tarifname:
                    basis_preis = _tarifzahl(entry.get('costs', '0.0'),
                                             f"{kat_name} {tarif_obj['name']} {entry_key} costs")
                    break
        else:
            for entry_key in tarifentries:
                entry = tarifentries[entry_key]
                timeranges = entry.get(tarifday, [])
                if not timeranges: continue
                for timerange in timeranges:
                    starttimeutime, endtimeutime = _zeitbereich(
                        timerange, monthday, currentyear,
                        f"{kat_name} {tarif_obj['name']} {entry_key} {tarifday}")
                    if now < starttimeutime or now > endtimeutime: continue
                    basis_preis = _tarifzahl(entry.get('costs', '0.0'),
                                             f"{kat_name} {tarif_obj['name']} {entry_key} costs")
                    break
                if basis_preis is not None: break
        if basis_preis is not None: break
    if basis_preis is None: return 0.0
    if kat_name in ["grid", "import"]:
        return basis_preis + _zuschlag(kat_obj, "fees", kat_name)
    if kat_name == "export" and basis_preis > 0:
        return basis_preis + _zuschlag(kat_obj, "hkn", kat_name)
    return basis_preis
def calculate_48h_profiles(tarifs_root, dyn_config, start_date, ist_feiertag, step_minutes=60):
    steps_per_hour = 60 // step_minutes
    total_steps = 72 * steps_per_hour
    half_step_minutes = step_minutes // 2

    grid_name = tarifs_root.get('grid', {}).get('selectedtarif', '')
    import_name = tarifs_root.get('import', {}).get('selectedtarif', '')
    export_name = tarifs_root.get('export', {}).get('selectedtarif', '')
    grid_profile, import_profile, export_profile = [], [], []
    calc_t = datetime.combine(start_date.date(), time.min)

    for step_idx in range(total_steps):
        tarif_check_time = calc_t + timedelta(minutes=half_step_minutes)
        t_str = tarif_check_time.strftime("%H:%M")
        lt = int(tarif_check_time.timestamp())
        currentyear = tarif_check_time.year
        monthday = tarif_check_time.strftime("%d.%m.%Y")
        day_idx = tarif_check_time.weekday()
        tarifday = 'saturday' if day_idx == 5 else ('sunday' if day_idx == 6 else 'weekday')
        g_cost = get_aktueller_preis('grid', {'config_key': 'grid_name_key'}, tarifs_root, dyn_config, lt, monthday, currentyear, tarifday, ist_feiertag, t_str, False) or 0.0
        i_cost = get_aktueller_preis('import', {'config_key': 'import_name_key'}, tarifs_root, dyn_config, lt, monthday, currentyear, tarifday, ist_feiertag, t_str, False) or 0.0
        e_cost = get_aktueller_preis('export', {'config_key': 'export_name_key'}, tarifs_root, dyn_config, lt, monthday, currentyear, tarifday, ist_feiertag, t_str, False) or 0.0
        grid_profile.append(g_cost)
        import_profile.append(i_cost)
        export_profile.append(e_cost)
        calc_t += timedelta(minutes=step_minutes)
    buy_profile = [round(grid_profile[t] + import_profile[t], 4) for t in range(total_steps)]
    sell_profile = [round(export_profile[t], 4) for t in range(total_steps)]
    return buy_profile, sell_profile

def fetch_live_soe():
    bat_folder = '/opt/rrd/bat/'
    rrd_files = glob.glob(os.path.join(bat_folder, '*.rrd'))
    if not rrd_files:
        syslog.syslog(syslog.LOG_ERR, "Fehler: Keine active Batterie-RRD im Verzeichnis gefunden.")
        return None
    rrd_path = rrd_files[0]
    try:
        upd = rrdtool.lastupdate(rrd_path)
        if 'ds' in upd and 'soe' in upd['ds']:
            return float(upd['ds']['soe'])
        elif 'ds' in upd and isinstance(upd['ds'], dict):
            if 'soe' in upd['ds']: return float(upd['ds']['soe'])
            vals = list(upd['ds'].values())
            if len(vals) >= 3: return float(vals[2])
    except Exception as e:
        syslog.syslog(syslog.LOG_ERR, f"Fehler beim Auslesen des Live-SOE aus {os.path.basename(rrd_path)}: {e}")
    return None
def fetch_raw_rrd_prognosen_from_midnight(step_minutes=60):
    now_dt = datetime.now()
    local_midnight = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    daystart_ts = int(local_midnight.timestamp())
    dayend_ts = daystart_ts + (48 * 3600)

    bucket_sec = step_minutes * 60
    total_buckets = 48 * (60 // step_minutes)

    def get_covered_buckets(current_ts, step):
        first_b = (current_ts - daystart_ts) // bucket_sec
        last_b = (current_ts + max(int(step), 1) - 1 - daystart_ts) // bucket_sec
        for b in range(max(0, first_b), min(total_buckets, last_b + 1)):
            yield b

    accumulated_pv = [0.0 for _ in range(total_buckets)]
    accumulated_cons = [0.0 for _ in range(total_buckets)]
    accumulated_lp_flex_deduction = [0.0 for _ in range(total_buckets)]

    pv_counts = [0 for _ in range(total_buckets)]
    cons_counts = [0 for _ in range(total_buckets)]
    flex_counts = [0 for _ in range(total_buckets)]
    mppt_folder = '/opt/rrd/pred/'
    mppt_count = 0

    for filename in glob.glob(os.path.join(mppt_folder, '*-*-*-*-*.rrd')):
        if '.tmp' in filename: continue
        try:
            result = rrdtool.fetch(filename, "AVERAGE", '-s', str(daystart_ts), '-e', str(dayend_ts), '-r', str(bucket_sec))
            start, end, step = result[0]
            ds = result[1]
            rows = result[2]
            for idx, row in enumerate(rows):
                current_ts = start + (idx * step)
                for bucket_idx in get_covered_buckets(current_ts, step):
                    if row[0] is not None:
                        accumulated_pv[bucket_idx] += float(row[0])
                        pv_counts[bucket_idx] += 1
            mppt_count += 1
        except: pass

    cons_file = os.path.join(mppt_folder, 'predictions_cons.rrd')
    if not os.path.exists(cons_file):
        cons_file = os.path.join(mppt_folder, 'predictions_cons.rrd.tmp')
    if os.path.exists(cons_file):
        try:
            result = rrdtool.fetch(cons_file, "AVERAGE", '-s', str(daystart_ts), '-e', str(dayend_ts), '-r', str(bucket_sec))
            start, end, step = result[0]
            ds = result[1]
            rows = result[2]
            for idx, row in enumerate(rows):
                current_ts = start + (idx * step)
                for bucket_idx in get_covered_buckets(current_ts, step):
                    if row[0] is not None:
                        accumulated_cons[bucket_idx] += float(row[0])
                        cons_counts[bucket_idx] += 1
        except: pass

    flex_hist_file = os.path.join(mppt_folder, 'predictions_flex_history.rrd')
    if os.path.exists(flex_hist_file):
        try:
            result = rrdtool.fetch(flex_hist_file, "AVERAGE", '-s', str(daystart_ts), '-e', str(dayend_ts), '-r', str(bucket_sec))
            start, end, step = result[0]
            ds = result[1]
            rows = result[2]
            for idx, row in enumerate(rows):
                current_ts = start + (idx * step)
                for bucket_idx in get_covered_buckets(current_ts, step):
                    if row[0] is not None and row[1] is not None:
                        power_val = float(row[0])
                        lp_mode_active = float(row[1])
                        if lp_mode_active > 0.5:
                            accumulated_lp_flex_deduction[bucket_idx] += power_val
                            flex_counts[bucket_idx] += 1
        except: pass

    for h in range(total_buckets):
        if pv_counts[h] > 0 and mppt_count > 0:
            points_per_mppt = pv_counts[h] / mppt_count
            accumulated_pv[h] = accumulated_pv[h] / points_per_mppt
        else: accumulated_pv[h] = 0.0

        if cons_counts[h] > 0:
            accumulated_cons[h] = accumulated_cons[h] / cons_counts[h]
        else: accumulated_cons[h] = 0.0
        if flex_counts[h] > 0:
            accumulated_lp_flex_deduction[h] = accumulated_lp_flex_deduction[h] / flex_counts[h]
        else: accumulated_lp_flex_deduction[h] = 0.0

        accumulated_cons[h] = max(0.0, accumulated_cons[h] - accumulated_lp_flex_deduction[h])

    return accumulated_pv, accumulated_cons
def optimize_system_schedule(
    capacity_kwh, max_charge_kw, max_discharge_kw,
    current_soc_pct, min_soc_pct, max_soc_pct,
    buy_profile, sell_profile, pv_forecast_profile, consumption_profile,
    flex_kw, flex_hours, flex_price_threshold, flex_already_run,
    start_step_of_day, step_minutes,
    min_charge_trigger, min_discharge_trigger, eff, amortization_cost,
    economic_threshold, min_export_yesterday, min_export_today, min_export_tomorrow,
    max_export_yesterday, max_export_today, max_export_tomorrow,
    selfc_yesterday_evening, selfc_today_morning, selfc_today_evening,
    selfc_tomorrow_morning, selfc_tomorrow_evening, selfc_overtomorrow_morning,
    export_spread_yesterday, export_spread_today, export_spread_tomorrow,
    charge_incentive_mode="early", discharge_incentive_mode="early",
    market_premium=0.0, matrix_debug=None, solver_debug=None, price_debug=None, opmode_debug=None,
    battype=None,sellsource_missing=False,peak_shaving_kw=None,max_grid_kw=None
):
    steps_per_hour = 60 // step_minutes
    dt_hours = step_minutes / 60.0
    steps_per_day = 24 * steps_per_hour
    steps_half_day = 12 * steps_per_hour
    N = 48 * steps_per_hour

    if flex_price_threshold > 0:
        flex_price_threshold = flex_price_threshold + 0.001

    current_soc_kwh = capacity_kwh * (current_soc_pct / 100.0)
    min_soc_kwh = capacity_kwh * (min_soc_pct / 100.0)
    max_soc_kwh = capacity_kwh * (max_soc_pct / 100.0)
    max_export_p = max(sell_profile) if max(sell_profile) > 0 else 1.0

    # -------------------------------------------------------------------------
    # PART 1: Eigenvebrauchs-Modus Stunden Mappings (0-12 / 12-24)
    # -------------------------------------------------------------------------
    step_selfc_active = [True for _ in range(N)]
    steps_left_today = steps_per_day - start_step_of_day

    for t in range(N):
        # Berechne den absoluten Zeitschritt für diesen Index t
        abs_step = (start_step_of_day + t) % steps_per_day

        # Bestimme zuerst, ob der Index t noch zu Heute, zu Morgen oder zu Übermorgen gehört
        if t < steps_left_today:
            # --- HEUTE ---
            if abs_step < steps_half_day:
                step_selfc_active[t] = selfc_today_morning
            else:
                step_selfc_active[t] = selfc_today_evening

        elif t < (steps_left_today + steps_per_day):
            # --- MORGEN ---
            if abs_step < steps_half_day:
                step_selfc_active[t] = selfc_tomorrow_morning
            else:
                step_selfc_active[t] = selfc_tomorrow_evening

        else:
            # --- ÜBERMORGEN ---
            # Übermorgen fängt im rollierenden 48h-Fenster immer in der ersten Tageshälfte an
            if abs_step < steps_half_day:
                step_selfc_active[t] = selfc_overtomorrow_morning
            else:
                # Fallback falls das Fenster bis in den übermorgigen Nachmittag reicht
                step_selfc_active[t] = selfc_tomorrow_evening

    if opmode_debug:
        print("\n[DEBUG-MODUS-MAPPING] Geplante Betriebsmodi für die nächsten 48 Stunden:")
        print("-" * 75)
        for t in range(N):
            abs_step = (start_step_of_day + t) % steps_per_day
            abs_h = (abs_step * step_minutes) // 60
            abs_m = (abs_step * step_minutes) % 60
            mode_str = "EIGENVERBRAUCH" if step_selfc_active[t] else "MARKT-MODUS"
            day_str = "Heute" if t < steps_left_today else "Morgen" if t < (steps_left_today + steps_per_day) else "Übermorgen"

            if t == 0 or step_selfc_active[t] != step_selfc_active[t-1] or (abs_m == 0 and abs_h in (0, 8, 16, 23)):
                print(f"  Index {t:03d} -> {day_str} {abs_h:02d}:{abs_m:02d} Uhr: {mode_str}")
        print("-" * 75)

    # -------------------------------------------------------------------------
    # PART 2: min_discharge_trigger berücksichtigen und originales Profil sichern
    # -------------------------------------------------------------------------
    # 1. Originales Profil sichern, damit PART 8 später die echten Werte anzeigt
    original_consumption_profile = list(consumption_profile)
    solver_consumption = list(consumption_profile)

    # 2. Die Pre-Filterung für den mathematischen Solver durchführen
    for t in range(N):
        if pv_forecast_profile[t] < 0.1:
            notwendige_entladung_dc = solver_consumption[t] / eff
            if notwendige_entladung_dc < min_discharge_trigger:
                solver_consumption[t] = 0.0

    # 3. Wir überschreiben die lokale Variable, mit der die Solver-Matrix gebaut wird
    consumption_profile = solver_consumption

    # -------------------------------------------------------------------------
    # PART 3: Anreize generieren
    # -------------------------------------------------------------------------
    # Incentive-Vektoren (Anreize) generieren
    inc_base = 1e-5 / steps_per_hour
    if charge_incentive_mode == "early":
        charge_incentive = [-inc_base * (N - t) for t in range(N)]
    elif charge_incentive_mode == "late":
        charge_incentive = [inc_base * (N - t) for t in range(N)]
    else:
        charge_incentive = [0.0 for _ in range(N)]

    if discharge_incentive_mode == "early":
        discharge_incentive = [-inc_base * (N - t) for t in range(N)]
    elif discharge_incentive_mode == "late":
        discharge_incentive = [inc_base * (N - t) for t in range(N)]
    else:
        discharge_incentive = [0.0 for _ in range(N)]
    # -------------------------------------------------------------------------
    # PART 4: Rollierende Kostenvektoren auf Zeitschrittbasis
    # -------------------------------------------------------------------------
    surplus_costs = ([1000.0 for _ in range(N)])
    curtailment_costs = [1e-3 for _ in range(N)]
    charge_costs = [0.0 for _ in range(N)]
    discharge_costs = [0.0 for _ in range(N)]
    grid_sell_costs = [0.0 for _ in range(N)]
    
    # Wir erstellen ein modifiziertes buy_profile für den mathematischen Solver
    solver_buy_profile = list(buy_profile)
    
    for t in range(N):
        p = sell_profile[t]
        abs_step = (start_step_of_day + t) % steps_per_day
        steps_left_today = steps_per_day - start_step_of_day

        # 1. Ermittle dynamisch den historischen Ladepreis von Mittag
        if t < steps_left_today:
            # --- HEUTE (Tag 1) ---
            if abs_step < steps_half_day: basis_ladepreis = min_export_yesterday
            else:                          basis_ladepreis = min_export_today
            aktueller_spread = export_spread_today
        elif t < (steps_left_today + steps_per_day):
            # --- MORGEN (Tag 2) ---
            if abs_step < steps_half_day: basis_ladepreis = min_export_today
            else:                          basis_ladepreis = min_export_tomorrow
            aktueller_spread = export_spread_tomorrow
        else:
            # --- ÜBERMORGEN ---
            basis_ladepreis = min_export_tomorrow
            aktueller_spread = export_spread_tomorrow

        # Gesamter erzielter Gewinn des Markthandels inkl. Prämie
        erzielter_handels_gewinn = aktueller_spread + market_premium

        if step_selfc_active[t]:
            discharge_costs[t] = discharge_incentive[t]
            charge_costs[t] = p - 0.0001 + amortization_cost + charge_incentive[t]
            grid_sell_costs[t] = 0.0
        else:
            discharge_costs[t] = discharge_incentive[t]
            charge_costs[t] = charge_incentive[t]
            grid_sell_costs[t] = -(p + market_premium)

            if erzielter_handels_gewinn < buy_profile[t]:
                # Künstliche Strafkosten auf dem Netzkauf, nur Teilverkauf erlaubt
                solver_buy_profile[t] = buy_profile[t] + max(0.05, erzielter_handels_gewinn + 0.01)
            else:
                # Gewinn ist grösser als der Netzkauf -> Normaler Preis, Komplettverkauf erlaubt
                solver_buy_profile[t] = buy_profile[t]

    c_objective_step1 = (
        charge_costs + discharge_costs + solver_buy_profile + grid_sell_costs +
        curtailment_costs + surplus_costs + ([0.0 for _ in range(N)])  # + Nx Null-Kosten für Binär
    )

    if price_debug:
        # =====================================================================
        # DEBUG-PRINT: KAUFMÄNNISCHE WERTETABELLE (NACH PART 4)
        # =====================================================================
        print("\n[DEBUG-OBJECTIVE-TERMS] Mathematische Gewichtung der Zielfunktion (CHF/kWh):")
        print("-" * 115)
        print("Index | Uhrzeit | Typ   | Kauf-P (Netz) | Verk-P (Börse) | Erlös (inkl. Pr) | Charge_Cost | Discharge_Cost | Grid_Sell_Cost")
        print("-" * 115)
        for t in range(N):
            abs_step = (start_step_of_day + t) % steps_per_day
            abs_h = (abs_step * step_minutes) // 60
            abs_m = (abs_step * step_minutes) % 60
            day_str = "H" if t < steps_left_today else "M"
            typ_str = "Self" if step_selfc_active[t] else "Markt"
            
            # Holen der Werte, die der Solver als Minimierungs-Koeffizienten sieht
            c_cost = charge_costs[t]
            d_cost = discharge_costs[t]
            b_cost = buy_profile[t]
            s_cost = grid_sell_costs[t]
            
            reeller_erloes = sell_profile[t] + market_premium
            
            print(f"  {t:03d} | {day_str} {abs_h:02d}:{abs_m:02d} | {typ_str:<5} |   {b_cost:.4f}    |    {sell_profile[t]:.4f}     |     {reeller_erloes:.4f}     |   {c_cost:+7.4f}   |    {d_cost:+7.4f}    |    {s_cost:+7.4f}")
        print("-" * 115 + "\n")
    # -------------------------------------------------------------------------
    # PART 5: Schranken / Bounds
    # -------------------------------------------------------------------------
    bounds_step1 = []

    # 5a: Schranken für Batterieladung
    for t in range(N):
        if capacity_kwh <= 0.0:
            bounds_step1.append((0.0, 0.0))
        else:
            bounds_step1.append((0.0, max_charge_kw))

    # 5b: Schranken für Batterieentladung
    for t in range(N):
        if capacity_kwh <= 0.0:
            bounds_step1.append((0.0, 0.0))
            continue

        notwendige_entladung_dc = consumption_profile[t] / eff

        if step_selfc_active[t]:
            if notwendige_entladung_dc < min_discharge_trigger:
                bounds_step1.append((0.0, 0.0))
            else:
                bounds_step1.append((0.0, min(max_discharge_kw, notwendige_entladung_dc)))
        else:
            abs_step = (start_step_of_day + t) % steps_per_day
            steps_left_today = steps_per_day - start_step_of_day

            # 1. Dynamische Gestehungskosten-Weiche für das gesamte 48h-Fenster
            if t < steps_left_today:
                # --- HEUTE (Tag 1) ---
                if abs_step < steps_half_day:
                    # Am Vormittag von Heute stammt der Strom von GESTERN
                    basis_ladepreis = min_export_yesterday
                else:
                    # Am Nachmittag von Heute wird mit HEUTE kalkuliert
                    basis_ladepreis = min_export_today

            elif t < (steps_left_today + steps_per_day):
                # --- MORGEN (Tag 2) ---
                if abs_step < steps_half_day:
                    # Am Vormittag von Morgen stammt der Strom von HEUTE
                    basis_ladepreis = min_export_today
                else:
                    # Am Nachmittag von Morgen wird mit MORGEN kalkuliert
                    basis_ladepreis = min_export_tomorrow
            else:
                # --- ÜBERMORGEN (Reststunden am Ende des 48h-Fensters) ---
                # Hier greift der Strom aus der morgigen Mittagsspitze
                basis_ladepreis = min_export_tomorrow

            # 2. Kaufmännische Gewinnschwelle basierend auf dem reinen Börsenpreis
            gewinnschwelle_export_boerse = (basis_ladepreis / eff) + economic_threshold
            aktueller_boersenpreis = sell_profile[t]

            # 3. Dynamische Schranken-Verteilung
            if aktueller_boersenpreis >= gewinnschwelle_export_boerse:
                # Der Preis deckt die echten historischen Gestehungskosten: Volle Freigabe!
                bounds_step1.append((0.0, max_discharge_kw))

            else:
                # Normaler oder tiefer Tarif: Kein Export/Zocken erlaubt!
                if pv_forecast_profile[t] >= consumption_profile[t]:
                    # Sonne reicht aus: Batterie bleibt hart zu!
                    bounds_step1.append((0.0, 0.0))
                else:
                    # Sonne reicht nicht aus: Nur die Lücke zur Eigenverbrauchsdeckung freigeben
                    fehlender_strom_ac = max(0.0, consumption_profile[t] - pv_forecast_profile[t])
                    fehlende_entladung_dc = fehlender_strom_ac / eff
                    bounds_step1.append((0.0, min(max_discharge_kw, fehlende_entladung_dc)))

    # 5c: Schranken für Netzkauf
    for t in range(N):
        obergrenze = peak_shaving_kw if peak_shaving_kw is not None else max_grid_kw
        bounds_step1.append((0.0, obergrenze))

    # 5d: Schranken für Netzverkauf
    for t in range(N):
        bounds_step1.append((0.0, max_grid_kw))

    # 5e: Schranken für PV-Abregelung
    for t in range(N):
        bounds_step1.append((0.0, max(0.0, pv_forecast_profile[t])))

    # 5f: Schranken für den Netz-Überschuss
    for t in range(N):
        bounds_step1.append((0.0, max_grid_kw))

    # 5g: Schranken für die Binärvariablen
    for t in range(N):
        bounds_step1.append((0.0, 1.0))
    #
    # Wirkungsgrad-Definitionen
    #
    if battype == "DC":
        coeff_eq_charge = 1.0
        coeff_ub_charge = 1.0
        coeff_eq_discharge = -eff
        coeff_ub_discharge = -1.0
    else:
        # AC-Kopplung (Verlust beim Laden am AC-Knoten)
        coeff_eq_charge = 1.0 / eff
        coeff_ub_charge = 1.0
        coeff_eq_discharge = -eff
        coeff_ub_discharge = -1.0 / eff

    # Entladen ist bei beiden Typen identisch (Verlust am AC-Knoten, hoher SoC-Abzug)

    # Gleichungs-Nebenbedingungen (Energieerhaltung pro Zeitschritt t)
    A_eq_1, b_eq_1 = [], []
    for t in range(N):
        row = [0.0 for _ in range(7 * N)]
        # Reine AC-Knoten-Betrachtung. Laden zieht exakt 1.0 vom PV-Überschuss ab.
        row[t]         = coeff_eq_charge
        row[N + t]     = coeff_eq_discharge
        row[2 * N + t] = -1.0
        row[3 * N + t] = 1.0
        row[4 * N + t] = 1.0
        row[5 * N + t] = -1.0
        A_eq_1.append(row)
        b_eq_1.append(pv_forecast_profile[t] - consumption_profile[t])

    # -------------------------------------------------------------------------
    # PART 6: Ungleichungs-Nebenbedingungen
    # -------------------------------------------------------------------------
    A_ub_1, b_ub_1 = [], []
    for t in range(N):
        # ---------------------------------------------------------------------
        # 6a: SoC-Begrenzung nach oben
        # ---------------------------------------------------------------------
        row = [0.0 for _ in range(7 * N)]
        for i in range(t + 1):
            # Im Akku landet: Laden * coeff_ub_charge * dt_hours (bei AC also Ladung * eff * dt_hours!)
            row[i] = coeff_ub_charge * dt_hours
            row[N + i] = coeff_ub_discharge * dt_hours
        A_ub_1.append(row)
        # Gedeckelt gegen den echten Netto-Freiraum
        b_ub_1.append(max_soc_kwh - current_soc_kwh)

        # ---------------------------------------------------------------------
        # 6b: SoC-Begrenzung nach unten
        # ---------------------------------------------------------------------
        row = [0.0 for _ in range(7 * N)]
        for i in range(t + 1):
            row[i] = -coeff_ub_charge * dt_hours
            row[N + i] = -coeff_ub_discharge * dt_hours
        A_ub_1.append(row)

        if current_soc_kwh < min_soc_kwh and t == 0:
            effektives_limit = current_soc_kwh
        else:
            effektives_limit = min_soc_kwh

        # Wir stellen sicher, dass b_ub im zulässigen positiven Bereich bleibt
        A_ub_wert = current_soc_kwh - effektives_limit
        b_ub_1.append(A_ub_wert)

        # ---------------------------------------------------------------------
        # 6c: Netzladeverbot
        # ---------------------------------------------------------------------
        row = [0.0 for _ in range(7 * N)]
        row[t] = 1.0  # Der AC-Stromabzug am Netzknoten
        A_ub_1.append(row)
        # Erlaubt maximal den echten physikalischen PV-Überschuss! Ein Nachladen aus dem Netz ist unmöglich.
        b_ub_1.append(max(0.0, pv_forecast_profile[t] - consumption_profile[t]))

        # ---------------------------------------------------------------------
        # 6d: SEPARATE HARDWARE-LIMITS FÜR LADEN UND ENTLADEN
        # ---------------------------------------------------------------------
        # Hardware-Limit für das LADEN (max_charge_kw)
        row_chg = [0.0 for _ in range(7 * N)]
        row_chg[t] = 1.0
        A_ub_1.append(row_chg)
        b_ub_1.append(max_charge_kw)

        # Hardware-Limit für das ENTLADEN (max_discharge_kw)
        row_dis = [0.0 for _ in range(7 * N)]
        row_dis[N + t] = 1.0

        A_ub_1.append(row_dis)
        b_ub_1.append(max_discharge_kw)

        # 6e: WIRKUNGSGRAD- UND SPREAD-SCHUTZRIEGEL
        aktuelle_opportunitaetskosten = sell_profile[t] if not step_selfc_active[t] else min_export_today
        kosten_batteriestrom = (aktuelle_opportunitaetskosten / eff) + amortization_cost

        # ---------------------------------------------------------------------
        # 6f: DYNAMISCHES PEAK-SHAVING (Begrenzung Netzkauf bis min_soc erreicht ist)
        # ---------------------------------------------------------------------
        if peak_shaving_kw is not None:
            row = [0.0 for _ in range(7 * N)]
            row[2 * N + t] = 1.0  # Gilt für die Variable NetzKauf[t]
            A_ub_1.append(row)
            b_ub_1.append(peak_shaving_kw)

        # ---------------------------------------------------------------------
        # 6g: ENTLADE-SCHUTZ: Verhindert unwirtschaftliche Entladungen
        # ---------------------------------------------------------------------
        if not step_selfc_active[t]:
            # --- MARKTMODUS ---
            # Dynamische Ermittlung der Preisbasis anhand der 24h-Zugehörigkeit im 48h-Fenster
            ladepreis_basis = min_export_today if t < steps_per_day else min_export_tomorrow
            reale_gestehungskosten = (ladepreis_basis / eff) + amortization_cost
            aktueller_erloes = sell_profile[t] + market_premium

            # Sperren, wenn der aktuelle Netzerlös die Gestehungskosten nicht deckt
            if aktueller_erloes < reale_gestehungskosten:
                row_dis = [0.0 for _ in range(7 * N)]
                row_dis[N + t] = 1.0
                A_ub_1.append(row_dis)
                b_ub_1.append(0.0)
        else:
            # --- EIGENVERBRAUCHSMODUS ---
            # Im Eigenverbrauch ist die Entladung wirtschaftlich, wenn die Vermeidung 
            # des Netzeinkaufs (buy_profile) wertvoller ist als der entgangene Export (sell_profile)
            # zuzüglich der Abnutzung (amortization_cost) und Wirkungsgradverluste.
            gestehungskosten_selfuse = (sell_profile[t] / eff) + amortization_cost

            if buy_profile[t] < gestehungskosten_selfuse:
                row_dis = [0.0 for _ in range(7 * N)]
                row_dis[N + t] = 1.0
                A_ub_1.append(row_dis)
                b_ub_1.append(0.0)

            # PV-ÜBERSCHUSS-CHECK: Wenn die Sonne ohnehin den Verbrauch deckt,
            # muss die Batterie nicht entladen werden.
            elif pv_forecast_profile[t] >= consumption_profile[t]:
                row_dis = [0.0 for _ in range(7 * N)]
                row_dis[N + t] = 1.0
                A_ub_1.append(row_dis)
                b_ub_1.append(0.0)

        # ---------------------------------------------------------------------
        # 6h: Harte physikalische Grenze für Netzexport
        # ---------------------------------------------------------------------
        row = [0.0 for _ in range(7 * N)]
        row[3 * N + t] = 1.0
        if step_selfc_active[t]:
            A_ub_1.append(row)
            pv_ueberschuss = max(0.0, pv_forecast_profile[t] - consumption_profile[t])
            b_ub_1.append(pv_ueberschuss)
        else:
            # Im Marktmodus: NetzVerk - (Akku_Entladen * eff) <= max(0, PV - Verbrauch)
            row[N + t] = -eff
            A_ub_1.append(row)
            pv_ueberschuss = max(0.0, pv_forecast_profile[t] - consumption_profile[t])
            b_ub_1.append(pv_ueberschuss)

        # ---------------------------------------------------------------------
        # 6i: Schnelle Sperren für den Markt-Fall
        # ---------------------------------------------------------------------
        if not step_selfc_active[t]:
            if (sell_profile[t] + market_premium) < -0.05: # Nur bei echtem Negativpreis sperren!
                row = [0.0 for _ in range(7 * N)]
                row[3 * N + t] = 1.0
                A_ub_1.append(row)
                b_ub_1.append(0.0)

        # ---------------------------------------------------------------
        # 6j: (Verhindert zeitgleiches Laden/Entladen physikalisch)
        # ---------------------------------------------------------------

        # Bedingung A: Akku_Laden[t] - max_charge_kw * BinärVariable[t] <= 0
        row_c = [0.0 for _ in range(7 * N)]  # Achtung: Jetzt 7 * N wegen der Binärvariablen
        row_c[t] = 1.0
        row_c[6 * N + t] = -max_charge_kw
        A_ub_1.append(row_c)
        b_ub_1.append(0.0)

        # Bedingung B: Akku_Entladen[t] + max_discharge_kw * BinärVariable[t] <= max_discharge_kw
        row_d = [0.0 for _ in range(7 * N)]
        row_d[N + t] = 1.0
        row_d[6 * N + t] = max_discharge_kw
        A_ub_1.append(row_d)
        b_ub_1.append(max_discharge_kw)
    # -------------------------------------------------------------------------
    # PART 7: SOC Ziele für jeden Tag
    # -------------------------------------------------------------------------
    ziel_soc_kwh = capacity_kwh * (max_soc_pct / 100.0)

    # --- ZIEL 1: Letzte Überschussstunde an TAG 1 (Heute) ---
    if steps_left_today > 0:
        t_ziel_heute = -1
        for t in range(steps_left_today - 1, -1, -1):
            if pv_forecast_profile[t] > consumption_profile[t]:
                t_ziel_heute = t
                break
        if t_ziel_heute >= 0:
            # Wir berechnen den maximal ladbaren Strom nur aus Stunden,
            # die kaufmännisch rentabel sind (Spread deckt Wandlung + Amortisation)!
            heute_markt_stunden = [idx for idx in range(steps_per_day) if not step_selfc_active[idx]]
            max_erloes_abend_h = max([sell_profile[idx] + market_premium for idx in heute_markt_stunden]) if heute_markt_stunden else 0.0

            valid_pv_sum_heute = 0.0
            for i in range(t_ziel_heute + 1):
                pv_ueber = max(0.0, pv_forecast_profile[i] - consumption_profile[i])
                if pv_ueber > 0.0:
                    # Wenn Marktmodus: Prüfe ob die Ladekosten den Abend-Ertrag sprengen
                    if not step_selfc_active[i]:
                        reale_lade_kosten = sell_profile[i] + market_premium
                        if (reale_lade_kosten / eff) + amortization_cost > max_erloes_abend_h:
                            continue # Diese Stunde ist gesperrt, also NICHT zum Ladeziel dazuzählen!
                    valid_pv_sum_heute += min(max_charge_kw, pv_ueber) * dt_hours

            max_ladbar_heute = valid_pv_sum_heute * coeff_ub_charge
            effektives_ziel_heute = min(ziel_soc_kwh, current_soc_kwh + max_ladbar_heute)

            row = [0.0 for _ in range(7 * N)]
            for i in range(t_ziel_heute + 1):
                row[i] = -coeff_ub_charge * dt_hours
                row[N + i] = -coeff_ub_discharge * dt_hours
            A_ub_1.append(row)
            b_ub_1.append(current_soc_kwh - effektives_ziel_heute)

    # --- ZIEL 2: Letzte Überschussstunde an TAG 2 (Morgen) ---
    start_search_day2 = max(0, steps_left_today)
    end_search_day2 = min(N, steps_left_today + steps_per_day)
    if start_search_day2 < N:
        t_ziel_morgen = -1
        for t in range(end_search_day2 - 1, start_search_day2 - 1, -1):
            if pv_forecast_profile[t] > consumption_profile[t]:
                t_ziel_morgen = t
                break
        if t_ziel_morgen >= 0:
            # Das gleiche kaufmännische Filtergitter für morgen anwenden
            morgen_markt_stunden = [idx for idx in range(steps_per_day, N) if not step_selfc_active[idx]]
            max_erloes_abend_m = max([sell_profile[idx] + market_premium for idx in morgen_markt_stunden]) if morgen_markt_stunden else 0.0

            valid_pv_sum_morgen = 0.0
            for i in range(start_search_day2, t_ziel_morgen + 1):
                pv_ueber = max(0.0, pv_forecast_profile[i] - consumption_profile[i])
                if pv_ueber > 0.0:
                    if not step_selfc_active[i]:
                        reale_lade_kosten = sell_profile[i] + market_premium
                        if (reale_lade_kosten / eff) + amortization_cost > max_erloes_abend_m:
                            continue
                    valid_pv_sum_morgen += min(max_charge_kw, pv_ueber) * dt_hours

            max_ladbar_morgen = valid_pv_sum_morgen * coeff_ub_charge
            effektives_ziel_morgen = min(ziel_soc_kwh, current_soc_kwh + max_ladbar_morgen)

            row = [0.0 for _ in range(7 * N)]
            for i in range(start_search_day2, t_ziel_morgen + 1):
                row[i] = -coeff_ub_charge * dt_hours
                row[N + i] = -coeff_ub_discharge * dt_hours
            A_ub_1.append(row)
            b_ub_1.append(0.0)
    # -------------------------------------------------------------------------
    # PART 8: Debug Optionen für den Solver, Solver Aufruf
    # -------------------------------------------------------------------------
    if matrix_debug:
        with open("/tmp/matrix_debug.txt", "w") as f:
            f.write(f"--- BOUNDS ({len(bounds_step1)} Variablen) ---\n")
            for idx, b in enumerate(bounds_step1):
                f.write(f"Var {idx:03d}: {b}\n")
            f.write(f"\n--- RECHTE SEITE b_ub (Ungleichungen) ---\n")
            for idx, val in enumerate(b_ub_1):
                f.write(f"Zeile {idx:03d}: b_ub = {val}\n")

    solver_options = {}
    if solver_debug:
        solver_options = {'disp': True, 'presolve': False}
    else:
        solver_options = {'disp': False}

    integrality = np.zeros(7 * N)
    integrality[6 * N:] = 1

    # Bounds aufteilen in Min- und Max-Vektoren
    lb = [b_lo if b_lo is not None else -np.inf for (b_lo, _) in bounds_step1]
    ub = [b_hi if b_hi is not None else np.inf for (_, b_hi) in bounds_step1]
    milp_bounds = Bounds(lb, ub)

    # Constraints zusammenfassen (milp nutzt A_eq und A_ub kombiniert über obere/untere Schranken)
    # Für einen schnellen Umbau ist es am einfachsten, milp() die constraints mitzugeben:
    A_milp = np.vstack([A_eq_1, A_ub_1])

    # Untere und obere Grenzen für die Zeilen der Matrix definieren
    constraints_lb = np.concatenate([b_eq_1, [-np.inf for _ in range(len(b_ub_1))]])
    constraints_ub = np.concatenate([b_eq_1, b_ub_1])
    milp_constraints = LinearConstraint(A_milp, constraints_lb, constraints_ub)

    # Der eigentliche MILP-Solver-Aufruf (Nutzt unter der Haube ebenfalls 'highs')
    res_1 = milp(c=c_objective_step1, bounds=milp_bounds,
                 constraints=milp_constraints, integrality=integrality)

    if not res_1.success:
        print("\n❌ OPTIMIERUNG FEHLGESCHLAGEN! CODESCANNER START...")
        print(f"Solver-Nachricht: {res_1.message}\n")

        # --- AUTOMATISCHER WIDERSPRUCHS-DETEKTOR ---
        print("Prüfe unlösbare Kombinationen aus Bounds und Knotenbilanz (A_eq):")
        for t in range(N):
            # Hole die Schranken für diesen Zeitschritt t aus bounds_step1
            _, max_laden     = bounds_step1[t]
            _, max_entladen  = bounds_step1[N + t]
            _, max_buy       = bounds_step1[2 * N + t]
            _, max_sell      = bounds_step1[3 * N + t]
            _, max_curt      = bounds_step1[4 * N + t]
            _, max_slack     = bounds_step1[5 * N + t]

            rhs_eq = pv_forecast_profile[t] - consumption_profile[t]

            # WIDERSPRUCH 1: Die Nacht-Falle im Marktmodus
            # Wenn PV=0 und Verbrauch da ist, MUSS die rechte Seite negativ sein.
            # Wenn alle Variablen-Obergrenzen auf 0.0 gezwungen sind, kann die Summe nie RHS ergeben!
            if rhs_eq < -1e-5 and max_laden == 0.0 and max_curt == 0.0:
                # Berechne das absolute Maximum, das physikalisch entladen werden DARF laut Bounds
                max_moegliches_akku_entladen = max_entladen if max_entladen is not None else 0.0
                max_moeglicher_netzkauf = max_buy if max_buy is not None else 999.0

                # Wenn der Entladetrigger (5b) oder Peak-Shaving (6f) den Netzkauf/Entladen blockiert:
                if max_moegliches_akku_entladen == 0.0 and max_moeglicher_netzkauf == 0.0:
                    abs_step = (start_step_of_day + t) % steps_per_day
                    abs_h = (abs_step * step_minutes) // 60
                    abs_m = (abs_step * step_minutes) % 60
                    print(f"🚨 ABSOLUTER WIDERSPRUCH um {abs_h:02d}:{abs_m:02d} Uhr (Index {t})!")
                    print(f"   -> Rechter Wert der Knotenbilanz (PV - Verbr) verlangt: {rhs_eq:.2f} kW")
                    print(f"   -> Aber bounds_step1 sperrt JEDEN Energiefluss für diesen Zeitschritt:")
                    print(f"      - Akku_Entladen max erlaubt: {max_entladen} kW")
                    print(f"      - NetzKauf max erlaubt:      {max_buy} kW")
                    print("   => ERGEBNIS: Das Haus hat Verbrauch, darf aber weder Netz noch Akku nutzen. Unlösbar!")

        # --- UNTERSUCHUNG DER UNGLEICHUNGSZEILEN ---
        # Gib uns im Klartext aus, welcher Block wie viele Zeilen belegt
        print(f"\nStruktur-Check der {len(b_ub_1)} Ungleichungszeilen:")
        print(f" - Zeilen 0 bis {N-1}: 6a (SoC nach oben)")
        print(f" - Zeilen {N} bis {2*N-1}: 6b (SoC nach unten)")
        print(f" - Zeilen {2*N} bis {3*N-1}: 6c (Netzladeverbot)")
        print(f" - Zeilen {3*N} bis {4*N-1}: 6d (Hardware-Limits Laden)")
        print(f" - Zeilen {4*N} bis {5*N-1}: 6d (Hardware-Limits Entladen)")
        print(f" - Restliche Zeilen ab {5*N}: Dynamische Riegel (6e - 6j)")

        print("\n==================================================\n")
        return []
    # -------------------------------------------------------------------------
    # PART 9: Verteilung der optionalen Flex-kWh NACH Ausführen des Solvers
    # -------------------------------------------------------------------------
    # Hybride Flex-Ebene (dynamische rollierende Kalendertags-Aufteilung)
    day1_indices = [t for t in range(min(N, steps_left_today))]
    day2_indices = [t for t in range(steps_left_today, min(N, steps_left_today + steps_per_day))]

    final_flex_schedule = [0.0 for _ in range(N)]
    for day_id, day_list in enumerate([day1_indices, day2_indices]):
        if not day_list:
            continue
        target_hours = max(0.0, flex_hours - flex_already_run) if day_id == 0 else flex_hours

        if flex_hours == -1:
            for t in day_list:
                if sell_profile[t] <= flex_price_threshold:
                    if battype == "DC":
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - res_1.x[t])
                    else:
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - (res_1.x[t] / eff))
                    final_flex_schedule[t] = min(flex_kw, residual_surplus)
        else:
            if target_hours <= 0:
                continue
            target_slots = int(round(target_hours * steps_per_hour))
            standard_matching_slots = []
            for t in day_list:
                if sell_profile[t] <= flex_price_threshold:
                    if battype == "DC":
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - res_1.x[t])
                    else:
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - (res_1.x[t] / eff))
                    if residual_surplus >= flex_kw:
                        standard_matching_slots.append((t, sell_profile[t]))

            if len(standard_matching_slots) >= target_slots:
                standard_matching_slots.sort(key=lambda x: x[1])
                for slot_idx, _ in standard_matching_slots[:target_slots]:
                    final_flex_schedule[slot_idx] = flex_kw
            else:
                valid_candidates = []
                for t in day_list:
                    if battype == "DC":
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - res_1.x[t])
                    else:
                        residual_surplus = max(0.0, pv_forecast_profile[t] - consumption_profile[t] - (res_1.x[t] / eff))
                    if residual_surplus >= flex_kw:
                        valid_candidates.append((t, sell_profile[t]))
                valid_candidates.sort(key=lambda x: x[1])
                for slot_idx, _ in valid_candidates[:target_slots]:
                    final_flex_schedule[slot_idx] = flex_kw

    # -------------------------------------------------------------------------
    # PART 10: Nachbearbeitung-Block und Rückgabe der Solver-Daten
    # -------------------------------------------------------------------------
    schedule = []
    running_soc_kwh = current_soc_kwh

    consumption_profile = original_consumption_profile

    for t in range(N):
        # ---------------------------------------------------------------------
        # 10a: Solver-Ergebnisse für Batterie extrahieren und filtern
        # ---------------------------------------------------------------------
        c_power = res_1.x[t] if res_1.x[t] > 0.001 else 0.0
        d_power = res_1.x[N + t] if res_1.x[N + t] > 0.001 else 0.0
        if d_power < min_discharge_trigger: d_power = 0.0
        if c_power < min_charge_trigger: c_power = 0.0

        c_power_round = round(c_power, 2)
        d_power_round = round(d_power, 2)

        flex_device = round(final_flex_schedule[t], 2) if final_flex_schedule[t] > 0.005 else 0.0

        # ---------------------------------------------------------------------
        # 10b: AC-Netzknoten-Bilanz berechnen
        # ---------------------------------------------------------------------
        ac_charge_kw = c_power_round if battype == "DC" else (c_power_round / eff)
        netto_ac = pv_forecast_profile[t] + (d_power_round * eff) - consumption_profile[t] - ac_charge_kw
        netto_ac_round = round(netto_ac, 2)

        curtailment_kw = round(res_1.x[4 * N + t], 2) if (res_1.success and res_1.x[4 * N + t] > 0.01) else 0.0

        if (curtailment_kw > 0.0):
            if pv_forecast_profile[t] < consumption_profile[t]:
                curtailment_kw = 0.0

                # WICHTIG: Wir korrigieren auch den Anzeige-Wert der Batterieentladung für die Tabelle,
                # damit die physikalische Bilanz (PV + Akku_Ent = Verbrauch) im Log exakt aufgeht!
                if d_power_round > 0.0:
                    reale_luecke_ac = max(0.0, consumption_profile[t] - pv_forecast_profile[t])
                    d_power_round = round(reale_luecke_ac, 2)
        # ---------------------------------------------------------------------
        # 10c: Netz-Ein- und Verkaufsvariablen ermitteln
        # ---------------------------------------------------------------------
        # Die echten Variablen des Solvers direkt für die Tabelle auslesen (Rundungssicher)
        raw_grid_buy = res_1.x[2 * N + t] if res_1.x[2 * N + t] > 0.01 else 0.0
        raw_grid_sell = res_1.x[3 * N + t] if res_1.x[3 * N + t] > 0.01 else 0.0

        grid_buy = round(raw_grid_buy, 2)
        grid_sell = round(raw_grid_sell, 2)

        # ---------------------------------------------------------------------
        # 10d: Abriegelung bei negativen Marktpreisen visualisieren
        # ---------------------------------------------------------------------
        if (sell_profile[t] + market_premium) <= 0.0:
            grid_buy, grid_sell, curtailment_kw = 0.0, 0.0, max(0.0, netto_ac_round)

        # ---------------------------------------------------------------------
        # 10e: Fallback für Zeitschritte ohne jegliche Batterieaktivität
        # ---------------------------------------------------------------------
        if c_power_round <= 0.01 and d_power_round <= 0.01:
            if peak_shaving_kw is not None:
                # WICHTIG: Den normalen Netzkauf (Gruppe 3) für den aktuellen Zeitschritt t laden
                raw_grid_buy = res_1.x[2 * N + t] if res_1.x[2 * N + t] > 0.01 else 0.0
                # Den Überschuss (Gruppe 6) für den aktuellen Zeitschritt t laden
                raw_ueber = res_1.x[5 * N + t] if res_1.x[5 * N + t] > 0.01 else 0.0

                # Beide Werte zusammen ergeben den echten Netzbezug dieser Nachtstunde
                grid_buy = round(raw_grid_buy + raw_ueber, 2)
                grid_sell = 0.0
            else:
                rest_last = max(0.0, consumption_profile[t] - pv_forecast_profile[t])
                grid_buy = round(rest_last, 2)


        # ---------------------------------------------------------------------
        # 10f: Kapazitätsschutz bei vollständig geladenem Akku
        # ---------------------------------------------------------------------
        if step_selfc_active[t] and c_power > 0.0 and running_soc_kwh >= (max_soc_kwh - 0.01):
            grid_sell += c_power
            c_power = 0.0

        # ---------------------------------------------------------------------
        # 10g: SOC Anzeige unter Berücksichtigung von min_charge/min_discharge
        # trigger korrigieren
        # ---------------------------------------------------------------------
        d_power_soc = d_power_round
        c_power_soc = c_power_round
        if (c_power_soc < min_charge_trigger):
            c_power_soc = 0.0
        if (d_power_soc < min_discharge_trigger):
            d_power_soc = 0.0

        if battype == "DC":
            running_soc_kwh += (c_power_soc - d_power_soc) * dt_hours
        else:
            running_soc_kwh += (c_power_soc - (d_power_soc / eff)) * dt_hours

        running_soc_kwh = max(0.0, min(max_soc_kwh, running_soc_kwh))
        soc_pct = round((running_soc_kwh / capacity_kwh) * 100.0, 1) if capacity_kwh > 0 else 0.0

        # ---------------------------------------------------------------------
        # 10h: Anzeige des Zusatzgewinns bei Markthandel
        # --------------------------------------------------------------------
        if step_selfc_active[t]:
            zusatz_gewinn = 0.0
            debug_out_mode = "FALL 2 (Nur optmierter Lademodus /Deckung Eigenverbrauch)"
        else:
            zusatz_gewinn = ((d_power_round * sell_profile[t]) - (c_power_round * min_export_today) - (d_power_round * amortization_cost)) * dt_hours
            debug_out_mode = "FALL 1 (Markt-Handel)"

        tag_label = "Tag 1" if t in day1_indices else "Tag 2"
        prio_pct = round((1.0 - (sell_profile[t] / max_export_p)) * 100, 0) if max_export_p > 0 else 0

        # ---------------------------------------------------------------------
        # 10i: Fehlende Preise ausweisen/markieren
        # ---------------------------------------------------------------------
        # Bestimme, ob für diesen spezifischen Zeitschritt t die Preise ausgeblendet werden müssen
        # Wenn t in den Folgetag fällt (also nach den verbleibenden Stunden von heute) und sellsource_missing aktiv ist:
        steps_left_today = steps_per_day - start_step_of_day
        ist_blinde_stunde_morgen = sellsource_missing and (t >= steps_left_today)

        # Preisanzeige für Tabelle und JSON vorbereiten
        display_sell_price = "-" if ist_blinde_stunde_morgen else sell_profile[t]
        display_buy_price  = buy_profile[t] # Einkaufspreise (können auf Wunsch analog zu "-" werden)

        schedule.append({
            "step": t,
            "hour": t // steps_per_hour,
            "buy_p": display_buy_price,
            "sell_p": display_sell_price,  # Trägt bei Ausfall ein '-' ins JSON ein!
            "pv_kw": pv_forecast_profile[t], "load_kw": consumption_profile[t],
            "flex_kw": flex_device, "charge_kw": c_power_round, "discharge_kw": d_power_round,
            "grid_buy_kw": grid_buy, "grid_sell_kw": grid_sell, "curtailment_kw": curtailment_kw,
            "soc_kwh": round(running_soc_kwh, 2), "expected_soc_pct": soc_pct,
            "cashflow": round(zusatz_gewinn, 3) if not ist_blinde_stunde_morgen else 0.0,
            "prio_pct": int(prio_pct) if not ist_blinde_stunde_morgen else 0,
            "debug_mode": debug_out_mode, "tag_group": tag_label
        })

    return schedule
def check_float(value):
    if value == '' or value is None:
        return 0.0  # Fallback auf Standardwert bei leerem String
    try:
        return float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' ist keine gültige Fließkommazahl")

def get_minmax_export_for_day(target_date, tarifs_root, dyn_config, ist_feiertag, step_minutes=60):
    """Ermittelt den absolut niedrigsten und höchsten Exportpreis für einen bestimmten Tag (24h Scan)."""
    export_preise = []
    steps_per_day = 24 * (60 // step_minutes)
    base_dt = target_date.replace(hour=0, minute=0, second=0, microsecond=0)

    for s in range(steps_per_day):
        dt_step = base_dt + timedelta(minutes=s * step_minutes)
        t_str_check = dt_step.strftime("%H:%M")
        lt_s = int(dt_step.timestamp())
        monthday_s = dt_step.strftime("%d.%m.%Y")

        day_idx = dt_step.weekday()
        tarifday_s = 'saturday' if day_idx == 5 else ('sunday' if day_idx == 6 else 'weekday')

        e_cost = get_aktueller_preis(
            'export', {'config_key': 'export_name_key'},
            tarifs_root, dyn_config, lt_s, monthday_s, dt_step.year,
            tarifday_s, ist_feiertag, t_str_check, False
        ) or 0.0

        export_preise.append(e_cost)

    return (min(export_preise), max(export_preise))

def main():
    parser = argparse.ArgumentParser(description="PEVO Vorausschauende 48h Lineare EMS-Optimierung via Scipy.")
    parser.add_argument("-c", "--capacity", type=float, required=True)
    parser.add_argument("-d", "--date", type=str, default=None)
    parser.add_argument("-r", "--resolution", type=int, choices=(60, 15), default=60,
                        help="Zeitauflösung in Minuten: 60 (48 Schritte) oder 15 (192 Schritte)")
    parser.add_argument("-P", "--debugprice", action="store_true", default=False)
    parser.add_argument("-S", "--debugsolver", action="store_true", default=False)
    parser.add_argument("-M", "--debugmatrix", action="store_true", default=False)
    parser.add_argument("-O", "--debugopmode", action="store_true", default=False)

    parser.add_argument("--current-soc", type=float)
    parser.add_argument("--tarifs-yaml", type=str, default="/opt/rrd/tmp/tarifs.yaml")
    parser.add_argument("--min-soc", type=float, default=10.0)
    parser.add_argument("--max-soc", type=float, default=100.0)
    parser.add_argument("--max-charge", type=float, required=True)
    parser.add_argument("--min-charge-trigger", type=float, default=0.1, help="Mindest-Ladeleistung in kW")
    parser.add_argument("--max-discharge", type=float, required=True)
    parser.add_argument("--min-discharge-trigger", type=float, default=0)
    parser.add_argument("--max-grid", type=float, default=44.5, help="Maximale physikalische Netzanschlussleistung in kW (Bezug/Einspeisung)")
    parser.add_argument("--peak-shaving-kw", type=float, default=None, help="Maximale Netzkauf-Leistung in kW für Peak-Shaving (None = unbegrenzt)")

    parser.add_argument("--is-holiday", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--efficiency", type=float, default=95)

    parser.add_argument("--flex-kw", type=float, default=99.0)
    parser.add_argument("--flex-hours", type=float, default=-1)
    parser.add_argument("--flex-already-run", type=float, default=0)
    parser.add_argument("--flex-price-threshold", type=check_float, default=0)
    parser.add_argument("--amortization-cost", type=check_float, default=0.04)
    parser.add_argument("--min-profit-margin", type=check_float, default=0.0, help="Gewünschte Mindestrendite in CHF/kWh (z.B. 0.05 für 5 Rappen)")
    parser.add_argument("--uuid", type=str, default="")
    parser.add_argument("--battype", type=str, choices=["AC", "DC"], default="DC", help="Batterietyp: AC-gekoppelt oder DC-gekoppelt")
    parser.add_argument("--pdeliveryhour", type=int, default=19)

    parser.add_argument('--market-premium', type=check_float, default=0.0, help='Marktprämie in CHF (z.B. 0.03 für 3 Rappen)')
    parser.add_argument("--selfconsumption-only", action="store_true", default=False, help='Batterieentladung nur für Eigenverbrauch')
    parser.add_argument("--charge-incentive-mode", type=str, choices=["early", "late", "none"], default="early", help="Lade-Priorität bei identischen Preisen")
    parser.add_argument("--discharge-incentive-mode", type=str, choices=["early", "late", "none"], default="early", help="Entlade-Priorität bei identischen Preisen")
    parser.add_argument("--pv-forecast", type=str, default=None, help='Simulierte Produktionswerte als JSON-Array (48 oder 192 Werte)')
    parser.add_argument("--consumption", type=str, default=None, help='Simulierte Verbrauchswerte als JSON-Array (48 oder 192 Werte)')
    parser.add_argument('--buy-forecast', type=str, default=None, help='Simuliertes Netzeinkaufs-Preisprofil als JSON-Array (48 oder 192 Werte)')
    parser.add_argument('--sell-forecast', type=str, default=None, help='Simuliertes Netzverkaufs-Preisprofil als JSON-Array (72 oder 288 Werte)')

    parser.add_argument("--json-output", action="store_true")
    args = parser.parse_args()
    step_minutes = args.resolution
    steps_per_hour = 60 // step_minutes
    dt_hours = step_minutes / 60.0
    steps_per_day = 24 * steps_per_hour
    expected_len_48h = 48 * steps_per_hour
    expected_len_72h = 72 * steps_per_hour

    # 1. Check: Amortisationskosten dürfen nie kleiner als 0.0 CHF/kWh sein
    if args.amortization_cost < 0.0:
        print("WARNING: --amortization-cost darf nicht negativ sein. Wird auf 0.0 gesetzt.")
        args.amortization_cost = 0.0

    # 2. Check: Mindest-Entladetrigger darf nie kleiner als 0.0 kW sein
    if args.min_discharge_trigger < 0.0:
        print("WARNING: --min-discharge-trigger darf nicht negativ sein. Wird auf 0.0 gesetzt.")
        args.min_discharge_trigger = 0.0

    # 3. Check: Mindest-Ladetrigger darf nie kleiner als 0.0 kW sein
    if args.min_charge_trigger < 0.0:
        print("WARNING: --min-charge-trigger darf nicht negativ sein. Wird auf 0.0 gesetzt.")
        args.min_charge_trigger = 0.0

    # 4. Check: Wirkungsgrad darf nicht über 100% oder unter 1% liegen
    if args.efficiency > 100.0 or args.efficiency < 1.0:
        print("WARNING: Ungültiger Wirkungsgrad. Verwende Default von 95%.")
        args.efficiency = 95.0

    # 5. Check: Min. und Max. vertauscht? Damit es keine Fehlermeldung gibt
    # vertauschen wir Min./Max.
    if args.min_soc > args.max_soc:
        print(f"WARNING: --min-soc ({args.min_soc}%) ist grösser als --max-soc ({args.max_soc}%).")
        print("Die Werte wurden automatisch vertauscht, um einen Solver-Absturz zu verhindern.")
        # Werte elegant via Python-Tuple-Swap vertauschen
        args.min_soc, args.max_soc = args.max_soc, args.min_soc

    # 6. Get the current SOC
    # Check: SOC > current SOC
    # Check min/max SOC
    if args.current_soc is None:
        live_soc = fetch_live_soe()
        if live_soc is None:
            print("Kritischer Fehler: Live-SOE konnte nicht aus der RRD gelesen werden.")
            return
        final_soc = live_soc
    else:
        final_soc = args.current_soc

    if (final_soc > 100):
        final_soc = 100
    if (final_soc < 0):
        final_soc = 0

    if final_soc > args.max_soc:
        print(f"INFO: Aktueller SOC ({final_soc}%) liegt über max-soc ({args.max_soc}%). "
              f"Setze Start-SOC für den Solver auf {args.max_soc}%.")
        final_soc = args.max_soc
    elif final_soc < args.min_soc:
        print(f"INFO: Aktueller SOC ({final_soc}%) liegt unter min-soc ({args.min_soc}%). "
              f"Setze Start-SOC für den Solver auf {args.min_soc}%.")
        final_soc = args.min_soc

    buy_profile_input = None
    if args.buy_forecast:
        if args.buy_forecast.startswith('['):
            buy_profile_input = json.loads(args.buy_forecast)
        else:
            with open(args.buy_forecast, 'r') as f:
                buy_profile_input = json.load(f)
        if len(buy_profile_input) != expected_len_48h:
            raise ValueError(f"Das --buy-forecast Array muss im {step_minutes}m-Modus exakt {expected_len_48h} Werte enthalten!")

    sell_profile_input = None
    if args.sell_forecast:
        if args.sell_forecast.startswith('['):
            sell_profile_input = json.loads(args.sell_forecast)
        else:
            with open(args.sell_forecast, 'r') as f:
                sell_profile_input = json.load(f)
        if len(sell_profile_input) != expected_len_72h:
            raise ValueError(f"Das --sell-forecast Array muss im {step_minutes}m-Modus exakt {expected_len_72h} Werte enthalten!")

    
    # Get the starting hour & step
    if args.date:
        target_date_obj = datetime.strptime(args.date, "%d.%m.%Y:%H:%M") # Akzeptiert nun den Doppelpunkt-Stunden-String
    else:
        target_date_obj = datetime.now()
    current_hour = target_date_obj.hour
    current_quarter = target_date_obj.minute // step_minutes
    start_step_of_day = (current_hour * steps_per_hour) + current_quarter

    dt_today = target_date_obj
    dt_yesterday = dt_today - timedelta(days=1)
    dt_tomorrow = dt_today + timedelta(days=1)

    with open(args.tarifs_yaml, 'r', encoding='utf-8') as f:
        yaml_data = yaml.safe_load(f)
    tarifs_root = yaml_data.get('tarifs', {})
    grid_name = tarifs_root.get('grid', {}).get('selectedtarif', '')
    import_name = tarifs_root.get('import', {}).get('selectedtarif', '')
    export_name = tarifs_root.get('export', {}).get('selectedtarif', '')
    dyn_config = {'tarifs': {'grid_name_key': grid_name, 'import_name_key': import_name, 'export_name_key': export_name}}

    ist_feiertag=False

    raw_buy_profile, raw_sell_profile = calculate_48h_profiles(
        tarifs_root, dyn_config, target_date_obj, args.is_holiday, step_minutes=step_minutes
    )

    # 1. Basis-Fallback: Erstmal die RRD-Liveprofile laden
    try:
        rrd_pv, rrd_cons = fetch_raw_rrd_prognosen_from_midnight(step_minutes=step_minutes)
        pv_profile = rrd_pv
        cons_profile = rrd_cons
    except Exception as e:
        print(f"Fehler beim Laden der RRD-Profile: {e}")
        return

    # 2. Unabhängiger CLI-Override für PV-Forecast
    if args.pv_forecast is not None:
        try:
            if args.pv_forecast.startswith('['):
                pv_profile = json.loads(args.pv_forecast)
            else:
                with open(args.pv_forecast, 'r') as f:
                    pv_profile = json.load(f)
        except Exception as e:
            print(f"Fehler beim Laden des PV-CLI-Profiles: {e}")
            return

    # 3. Unabhängiger CLI-Override für Consumption
    if args.consumption is not None:
        try:
            if args.consumption.startswith('['):
                cons_profile = json.loads(args.consumption)
            else:
                with open(args.consumption, 'r') as f:
                    cons_profile = json.load(f)
        except Exception as e:
            print(f"Fehler beim Laden des Consumption-CLI-Profiles: {e}")
            return

    # 4. Abschliessende Längenprüfung
    if len(pv_profile) != expected_len_48h or len(cons_profile) != expected_len_48h:
        print(f"Fehler: Im {step_minutes}m-Modus müssen exakt {expected_len_48h} Werte angegeben werden (PV={len(pv_profile)}, Cons={len(cons_profile)}).")
        return
    # =========================================================================
    # Tarife einlesen
    # =========================================================================
    if sell_profile_input is not None:
        full_sell_source = list(sell_profile_input)
    else:
        full_sell_source = list(raw_sell_profile)

    if buy_profile_input is not None:
        full_buy_source = list(buy_profile_input)
    else:
        full_buy_source = list(raw_buy_profile)

    # Initialisiere das Ausfalls-Flag
    sellsource_missing = False

    # Da raw_sell_profile ab Mitternacht läuft, ist morgen genau Index steps_per_day bis expected_len_48h:
    if len(full_sell_source) >= expected_len_48h and all(p == 0.0 for p in full_sell_source[steps_per_day:expected_len_48h]):
        if current_hour >= args.pdeliveryhour:
            print("WARNUNG: Es ist nach %s Uhr und KEINE EPEX-Daten für morgen verfügbar! Schalte in den SelfUse-Schutzmodus." % args.pdeliveryhour)
            sellsource_missing = True
            # Wir spiegeln NICHTS. Die Preise bleiben 0.0, damit der Solver keinen Handel treibt.
        else:
            # Vor 19:00 Uhr: Regulärer, temporärer Spiegel-Fallback (wie gewohnt)
            print("INFO: Morgen-Datei existiert noch nicht (vor %s Uhr). Temporäre Spiegelung aktiv." % args.pdeliveryhour)
            for t in range(steps_per_day):
                full_sell_source[steps_per_day + t] = full_sell_source[t]

    if len(full_sell_source) < expected_len_72h:
        for t in range(steps_per_day):
            full_sell_source.append(full_sell_source[steps_per_day + t])

    if len(full_buy_source) < expected_len_72h:
        full_buy_source = (full_buy_source + raw_buy_profile[len(full_buy_source):])[:expected_len_72h]

    # Das 48h-Fenster absolut zeitschrittgenau ab 'start_step_of_day' schneiden
    sell_profile = full_sell_source[start_step_of_day : start_step_of_day + expected_len_48h]
    buy_profile = full_buy_source[start_step_of_day : start_step_of_day + expected_len_48h]

    sell_profile_input_safe = full_sell_source

    steps_left_today = steps_per_day - start_step_of_day

    # TESTMODUS für Export Preise: Prüfen, ob ein vordefiniertes Profil per Kommandozeile (CMD) mitgegeben wurde
    if 'args' in locals() and hasattr(args, 'sell_forecast') and args.sell_forecast:
        print(f"INFO: Test-Modus aktiv. Min/Max-Preise für Gestern, Heute und Morgen direkt aus {expected_len_72h}-Array extrahiert.")

        # 1. Gestern: Die ersten 24 Stunden
        profile_yesterday = sell_profile_input[0:steps_per_day]
        min_export_yesterday = min(profile_yesterday) if profile_yesterday else 0.0
        max_export_yesterday = max(profile_yesterday) if profile_yesterday else 0.0

        # 2. Heute: Die nächsten 24 Stunden
        profile_today = sell_profile_input[steps_per_day:expected_len_48h]
        min_export_today = min(profile_today) if profile_today else 0.0
        max_export_today = max(profile_today) if profile_today else 0.0

        # 3. Morgen: Die letzten 24 Stunden
        profile_tomorrow = sell_profile_input[expected_len_48h:expected_len_72h]
        min_export_tomorrow = min(profile_tomorrow) if profile_tomorrow else 0.0
        max_export_tomorrow = max(profile_tomorrow) if profile_tomorrow else 0.0
    else:

        (min_export_yesterday, max_export_yesterday) = get_minmax_export_for_day(
            dt_yesterday, tarifs_root, dyn_config, ist_feiertag, step_minutes=step_minutes
        )
        (min_export_today, max_export_today) = get_minmax_export_for_day(
            dt_today, tarifs_root, dyn_config, ist_feiertag, step_minutes=step_minutes
        )

        # Min/Max für MORGEN (wir verwenden dazu nicht get_minmax_export_for_day(), weil wir die Rohdaten wollen
        # Beginnt exakt um Mitternacht (steps_left_today) und läuft genau 24 Stunden lang
        morgen_slice = sell_profile[steps_left_today : steps_left_today + steps_per_day]
        min_export_tomorrow = min(morgen_slice)
        max_export_tomorrow = max(morgen_slice)

    # Das Abriegelungs-Limit ist exakt die gespiegelte Marktprämie (z.B. -0.03 CHF bei 0.03 CHF Prämie)
    negative_price_limit = -1.0 * args.market_premium

    # Die PV- und Verbrauchsprofile werden NUR geshiftet, wenn sie LIVE aus den RRDs geladen wurden!
    if args.pv_forecast is None or args.consumption is None:
        # Live-RRD-Lauf -> Shiften ist notwendig
        pv_forecast_profile = (pv_profile[start_step_of_day:] + pv_profile[:start_step_of_day])[:expected_len_48h]
        consumption_profile = (cons_profile[start_step_of_day:] + cons_profile[:start_step_of_day])[:expected_len_48h]
    else:
        # Manueller JSON-Testlauf -> Die Werte stimmen bereits exakt ab Schritt 0!
        pv_forecast_profile = pv_profile[:expected_len_48h]
        consumption_profile = cons_profile[:expected_len_48h]

    eff = args.efficiency / 100.0
    amortization_cost = args.amortization_cost
    economic_threshold = max(amortization_cost, args.min_profit_margin)

    selfc_yesterday_evening = selfc_today_morning = selfc_today_evening = \
    selfc_tomorrow_morning = selfc_tomorrow_evening = \
    selfc_overtomorrow_morning = args.selfconsumption_only

    export_spread_yesterday = max_export_yesterday - min_export_yesterday
    export_spread_today = max_export_today - min_export_today
    export_spread_tomorrow = max_export_tomorrow - min_export_tomorrow
    # -------------------------------------------------------------------------
    # STRATEGY FOR THE FIRST HALF OF THE DAY (00:00 - 11:59 Uhr) - TEIL 1
    # -------------------------------------------------------------------------
    if current_hour < 12:
        # --- 1. CHECK YESTERDAY (EVENING) ---
        if (max_export_yesterday - economic_threshold) * eff < (min_export_yesterday / eff):
            selfc_yesterday_evening = True
            selfc_today_morning = True
        elif (export_spread_yesterday <= 0):
            selfc_today_morning = True

        if not selfc_yesterday_evening:
            min_sell_price_noon_yesterday = min_export_yesterday

            past_24h_window = range(0, min(steps_per_day, len(sell_profile_input_safe)))
            max_sell_price_evening_yesterday = max([sell_profile_input_safe[t] for t in past_24h_window])

            revenue_evening_incl_premium_yesterday = max_sell_price_evening_yesterday + args.market_premium
            revenue_noon_incl_premium_yesterday = min_sell_price_noon_yesterday + args.market_premium
            economic_spread_yesterday = (revenue_evening_incl_premium_yesterday * eff) - revenue_noon_incl_premium_yesterday

            if economic_spread_yesterday < economic_threshold:
                selfc_yesterday_evening = True
                selfc_today_morning = True

        # --- 2. CHECK TODAY (MORNING & EVENING) ---
        if (max_export_today - economic_threshold) * eff < (min_export_today / eff):
            selfc_today_evening = True

        if not selfc_today_morning:
            min_sell_price_noon_today = min_export_today
            today_24h_window = range(0, min(steps_per_day, len(sell_profile)))
            max_sell_price_evening_today = max([sell_profile[t] for t in today_24h_window])

            revenue_evening_incl_premium_today = max_sell_price_evening_today + args.market_premium
            revenue_noon_incl_premium_today = min_sell_price_noon_today + args.market_premium
            economic_spread_today = (revenue_evening_incl_premium_today * eff) - revenue_noon_incl_premium_today

            if economic_spread_today < economic_threshold:
                selfc_today_evening = True
        # --- 3. CHECK TOMORROW (MORNING & EVENING) ---
        # Reicht die Grundmarge morgen nicht, sperren wir konsequent MORGEN und ABEND!
        if (max_export_tomorrow - economic_threshold) * eff < (min_export_tomorrow / eff):
            selfc_tomorrow_morning = True
            selfc_tomorrow_evening = True

        if not selfc_tomorrow_morning:
            min_sell_price_noon_tomorrow = min_export_tomorrow
            tomorrow_window = range(steps_left_today, min(steps_left_today + steps_per_day, len(sell_profile)))
            max_sell_price_evening_tomorrow = max([sell_profile[t] for t in tomorrow_window])

            revenue_evening_incl_premium_tomorrow = max_sell_price_evening_tomorrow + args.market_premium
            revenue_noon_incl_premium_tomorrow = min_sell_price_noon_tomorrow + args.market_premium
            economic_spread_tomorrow = (revenue_evening_incl_premium_tomorrow * eff) - revenue_noon_incl_premium_tomorrow

            # Ist der Detail-Spread morgen zu gering, schalten wir ebenfalls BEIDE Hälften um!
            if economic_spread_tomorrow < economic_threshold:
                selfc_tomorrow_morning = True
                selfc_tomorrow_evening = True

        # --- 4. CHECK OVERTOMORROW (MORNING) ---
        # Default-Fallback gekoppelt an Morgen Vormittag
        selfc_overtomorrow_morning = selfc_tomorrow_morning

    # -------------------------------------------------------------------------
    # STRATEGY FOR THE SECOND HALF OF THE DAY (12:00 - 23:59 Uhr)
    # -------------------------------------------------------------------------
    else:
        if (max_export_yesterday - economic_threshold) * eff < (min_export_yesterday / eff):
            selfc_yesterday_evening = True
            selfc_today_morning = True

        if not selfc_yesterday_evening:
            min_sell_price_noon_yesterday = min_export_yesterday
            past_24h_window = range(0, min(steps_per_day, len(sell_profile_input_safe)))
            max_sell_price_evening_yesterday = max([sell_profile_input_safe[t] for t in past_24h_window])

            revenue_evening_incl_premium_yesterday = max_sell_price_evening_yesterday + args.market_premium
            revenue_noon_incl_premium_yesterday = min_sell_price_noon_yesterday + args.market_premium
            economic_spread_yesterday = (revenue_evening_incl_premium_yesterday * eff) - revenue_noon_incl_premium_yesterday

            if economic_spread_yesterday < economic_threshold:
                selfc_yesterday_evening = True
                selfc_today_morning = True

        # --- 1. CHECK TODAY (EVENING) ---
        if (max_export_today - economic_threshold) * eff < (min_export_today / eff):
            selfc_today_evening = True

        if not selfc_today_evening:
            min_sell_price_noon_today = min_export_today
            today_window = range(0, min(steps_per_day, len(sell_profile)))
            max_sell_price_evening_today = max([sell_profile[t] for t in today_window])

            revenue_evening_incl_premium_today = max_sell_price_evening_today + args.market_premium
            revenue_noon_incl_premium_today = min_sell_price_noon_today + args.market_premium
            economic_spread_today = (revenue_evening_incl_premium_today * eff) - revenue_noon_incl_premium_today

            if economic_spread_today < economic_threshold:
                selfc_today_evening = True
        else:
            # Wenn heute Nachmittag Eigenverbrauch ist, dann ist es morgen auch der Fall
            selfc_tomorrow_morning = True

        # --- 2. CHECK TOMORROW (MORNING & EVENING) ---
        # Reicht die Grundmarge für Morgen nicht, sperren wir BEIDE Hälften (Morgen und Abend)!
        if (max_export_tomorrow - economic_threshold) * eff < (min_export_tomorrow / eff):
            selfc_tomorrow_morning = True

        # Wir prüfen den Detail-Spread. Ist er zu gering, schalten wir
        # ebenfalls konsequent BEIDE morgigen Tageshälften auf Eigenverbrauch.
        if not selfc_tomorrow_morning:
            min_sell_price_noon_tomorrow = min_export_tomorrow
            tomorrow_window = range(steps_left_today, min(steps_left_today + steps_per_day, len(sell_profile))) if len(sell_profile) >= expected_len_48h else range(0, len(sell_profile))
            max_sell_price_evening_tomorrow = max([sell_profile[t] for t in tomorrow_window])

            revenue_evening_incl_premium_tomorrow = max_sell_price_evening_tomorrow + args.market_premium
            revenue_noon_incl_premium_tomorrow = min_sell_price_noon_tomorrow + args.market_premium
            economic_spread_tomorrow = (revenue_evening_incl_premium_tomorrow * eff) - revenue_noon_incl_premium_tomorrow

            if economic_spread_tomorrow < economic_threshold:
                selfc_tomorrow_morning = True
                selfc_tomorrow_evening = True

        # --- 3. CHECK OVERTOMORROW (MORNING) ---
        # Default-Fallback gekoppelt an Morgen Vormittag
        if sellsource_missing:
            # Wir erzwingen den sicheren Eigenverbrauchsmodus für den gesamten Folgetag
            selfc_tomorrow_morning     = True  # 1 (Self)
            selfc_tomorrow_evening     = True  # 1 (Self)
            selfc_overtomorrow_morning = True  # 1 (Self)
    # =========================================================================
    # CHRONOLOGICAL MAPPING OF ECONOMIC FLAGS TO SOLVER BLOCKS
    # =========================================================================
    if current_hour < 12:
        # Situation 1: Morning Run
        block1_selfc = selfc_today_morning        # From NOW to 11:59 today
        block2_selfc = selfc_today_evening        # From 12:00 to 23:59 today
        block3_selfc = selfc_tomorrow_morning     # From 00:00 to 11:59 tomorrow
        block4_selfc = selfc_tomorrow_evening     # From 12:00 to 23:59 tomorrow
    else:
        # Situation 2: Afternoon Run
        block1_selfc = selfc_today_evening        # From NOW to 23:59 today
        block2_selfc = selfc_tomorrow_morning     # From 00:00 to 11:59 tomorrow
        block3_selfc = selfc_tomorrow_evening     # From 12:00 to 23:59 tomorrow
        block4_selfc = selfc_overtomorrow_morning # From 00:00 to 11:59 overtomorrow

    if (args.debugopmode):
        print("\nStatus der logischen Tageshälften:")
        print("-" * 95)
        print(f"  selfc_yesterday_evening    = {selfc_yesterday_evening:<5} "
              f"({'Self' if selfc_yesterday_evening else 'Markt':<5}) "
              f"[Gestern: Min={min_export_yesterday:.3f}, Max={max_export_yesterday:.3f}]")

        print(f"  selfc_today_morning        = {selfc_today_morning:<5} "
              f"({'Self' if selfc_today_morning else 'Markt':<5}) "
              f"[Heute:   Min={min_export_today:.3f}, Max={max_export_today:.3f}]")

        print(f"  selfc_today_evening        = {selfc_today_evening:<5} "
              f"({'Self' if selfc_today_evening else 'Markt':<5}) "
              f"[Heute:   Min={min_export_today:.3f}, Max={max_export_today:.3f}]")

        print(f"  selfc_tomorrow_morning     = {selfc_tomorrow_morning:<5} "
              f"({'Self' if selfc_tomorrow_morning else 'Markt':<5}) "
              f"[Morgen:  Min={min_export_tomorrow:.3f}, Max={max_export_tomorrow:.3f}]")

        print(f"  selfc_tomorrow_evening     = {selfc_tomorrow_evening:<5} "
              f"({'Self' if selfc_tomorrow_evening else 'Markt':<5}) "
              f"[Morgen:  Min={min_export_tomorrow:.3f}, Max={max_export_tomorrow:.3f}]")

        print(f"  selfc_overtomorrow_morning = {selfc_overtomorrow_morning:<5} "
              f"({'Self' if selfc_overtomorrow_morning else 'Markt':<5}) "
              f"[Morgen:  Min={min_export_tomorrow:.3f}, Max={max_export_tomorrow:.3f}]")
        print("-" * 95)

    print("INFO: Launching single 48h optimization with 4-block time-bands...")
    schedule = optimize_system_schedule(
        capacity_kwh=args.capacity, max_charge_kw=args.max_charge,
        max_discharge_kw=args.max_discharge,
        current_soc_pct=final_soc, min_soc_pct=args.min_soc, max_soc_pct=args.max_soc,
        buy_profile=buy_profile, sell_profile=sell_profile, # Ungekürzte 48h Original-Profile!
        pv_forecast_profile=pv_forecast_profile, consumption_profile=consumption_profile,
        flex_kw=args.flex_kw, flex_hours=args.flex_hours, flex_price_threshold=args.flex_price_threshold,
        flex_already_run=args.flex_already_run,
        start_step_of_day=start_step_of_day, step_minutes=step_minutes,
        min_charge_trigger=args.min_charge_trigger,
        min_discharge_trigger=args.min_discharge_trigger,
        eff=eff,
        amortization_cost=amortization_cost,
        economic_threshold=economic_threshold,
        min_export_yesterday=min_export_yesterday, min_export_today=min_export_today, min_export_tomorrow=min_export_tomorrow,
        max_export_yesterday=max_export_yesterday, max_export_today=max_export_today, max_export_tomorrow=max_export_tomorrow,
        selfc_yesterday_evening=selfc_yesterday_evening,
        selfc_today_morning=selfc_today_morning,
        selfc_today_evening=selfc_today_evening,
        selfc_tomorrow_morning=selfc_tomorrow_morning,
        selfc_tomorrow_evening=selfc_tomorrow_evening,
        selfc_overtomorrow_morning=selfc_overtomorrow_morning,
        export_spread_yesterday=export_spread_yesterday,
        export_spread_today=export_spread_today,
        export_spread_tomorrow=export_spread_tomorrow,
        charge_incentive_mode=args.charge_incentive_mode,
        discharge_incentive_mode=args.discharge_incentive_mode,
        market_premium=args.market_premium,
        matrix_debug=args.debugmatrix,
        solver_debug=args.debugsolver,
        price_debug=args.debugprice,
        opmode_debug=args.debugopmode,
        battype=args.battype,
        sellsource_missing=sellsource_missing,
        peak_shaving_kw=args.peak_shaving_kw,
        max_grid_kw=args.max_grid
    )
    if schedule:
        if args.json_output:
            print(json.dumps(schedule))
            return

        print("48h EMS-OPTIMIERUNGS-PLAN")
        # Neue Spalte "Abreg" hinter NetzVerk eingefügt
        print("Zeit  | Kauf-P | Verk-P | PV    | Verbr | FlexGer | Akku Lad | Akku Ent | NetzKauf | NetzVerk | Abreg   | Akku-SOC       | Prio-% | Cashflow")
        print("-" * 145)

        total_abreg_einsparung_t1 = 0.0
        total_abreg_einsparung_t2 = 0.0

        for e in schedule:
            abs_step = (start_step_of_day + e['step']) % steps_per_day
            display_hour = (abs_step * step_minutes) // 60
            display_min  = (abs_step * step_minutes) % 60
            if e['step'] > 0 and abs_step == 0:
                # Trennlinie um 11 Zeichen verlängert wegen der neuen Spalte
                print(f"--- FOLGETAG -------------------------------------------------------------------------------------------------------------------")

            c = f"{e['charge_kw']:.2f}kW" if e['charge_kw'] > 0 else "-"
            d = f"{e['discharge_kw']:.2f}kW" if e['discharge_kw'] > 0 else "-"
            b = f"{e['grid_buy_kw']:.2f}kW" if e['grid_buy_kw'] > 0 else "-"
            s = f"{e['grid_sell_kw']:.2f}kW" if e['grid_sell_kw'] > 0 else "-"
            fx = f"{e['flex_kw']:.2f}kW" if e['flex_kw'] > 0 else "-"

            # Neue Variable für die Abregelung (holt den Wert aus dem e-Diktat)
            abreg_val = e.get('curtailment_kw', 0.0)
            abreg = f"{abreg_val:.2f}kW" if abreg_val > 0.0 else "-"

            # Einsparung nur berechnen, wenn sell_p eine echte Zahl (kein "-") ist!
            if abreg_val > 0.0 and e['sell_p'] != "-":
                einsparung = abreg_val * dt_hours * (float(e['sell_p']) + args.market_premium) * -1
                if e['step'] < steps_per_day:
                    total_abreg_einsparung_t1 += einsparung
                else:
                    total_abreg_einsparung_t2 += einsparung

            # === String-Weichen für die Preise vorbereiten ===
            sp_str = f"{e['sell_p']}" if e['sell_p'] == "-" else f"{e['sell_p']:.4f}"
            bp_str = f"{e['buy_p']}"  if e['buy_p']  == "-" else f"{e['buy_p']:.4f}"

            # Angepasster Print mit den sicheren Text-Variablen bp_str und sp_str
            print(f"{display_hour:02d}:{display_min:02d} | {bp_str:<6} | {sp_str:<6} | {e['pv_kw']:<5.2f} | {e['load_kw']:<5.2f} | {fx:<7} | {c:<8} | {d:<8} | {b:<8} | {s:<8} | {abreg:<7} | {e['soc_kwh']:.2f}kWh({e['expected_soc_pct']:.1f}%) | {e['prio_pct']:<5}% | {e['cashflow']:.2f} CHF")

        # Abschlusslinie ebenfalls verlängert auf 139 Zeichen
        print("-" * 139)

        eff_factor = args.efficiency / 100.0

        # 1. Gestern zu Heute
        p_min_t1 = min(sell_profile[:steps_per_day])
        p_max_t1 = max(sell_profile[:steps_per_day])
        diff_t1 = p_max_t1 - p_min_t1

        # 2. Heute zu Morgen
        p_min_t2 = min(sell_profile[steps_per_day:expected_len_48h])
        p_max_t2 = max(sell_profile[steps_per_day:expected_len_48h])
        diff_t2 = p_max_t2 - p_min_t2

        # Der reale Mittags-Erlös an der Anlage ist (Börsenpreis + Marktprämie)
        realer_mittags_erlos_ac = min_export_today + args.market_premium

        # Um diesen Erlös am Abend zu ersetzen, müssen wir die Speicherverluste (1 / eff)
        # und die harten Degradationskosten einrechnen.
        # Davon ziehen wir am Ende die Marktprämie ab,
        # da wir sie abends ja wieder bar ausgezahlt bekommen.
        schwelle_export = (realer_mittags_erlos_ac / eff_factor) + economic_threshold - args.market_premium

        first_item = schedule[0]
        print(f"\n[EMS-DIAGNOSE-DEBUGGER]")
        print(f"Aktiver Steuerungs-Pfad:                        {first_item['debug_mode']}")
        print(f"Export-Preisspanne Tag 1 (Min / Max):           {p_min_t1:.4f} CHF / {p_max_t1:.4f} CHF (Diff: {diff_t1:.4f} CHF)")
        print(f"Export-Preisspanne Tag 2 (Min / Max):           {p_min_t2:.4f} CHF / {p_max_t2:.4f} CHF (Diff: {diff_t2:.4f} CHF)")
        print(f"Berechnete Gewinnschwelle für Export:           {schwelle_export:.3f} CHF (Basis Mittag: {min_export_today:.4f} CHF)")
        print(f"Summe Ladeleistung im Plan:                     {sum(e['charge_kw'] * dt_hours for e in schedule):.2f} kWh")
        print(f"Summe FlexGer-Leistung im Plan:                 {sum(e['flex_kw'] * dt_hours for e in schedule):.2f} kWh")
        print(f"Zusatzgewinn Tag 1 durch Batterienutzung:       {sum(e['cashflow'] for e in schedule if e['tag_group'] == 'Tag 1'):.2f} CHF")
        print(f"Vermiedener Verlust Tag 1 durch Abregelung:     {total_abreg_einsparung_t1:.2f} CHF")
        print(f"Zusatzgewinn Tag 2 durch Batterienutzung:       {sum(e['cashflow'] for e in schedule if e['tag_group'] == 'Tag 2'):.2f} CHF")
        print(f"Vermiedener Verlust Tag 2 durch Abregelung:     {total_abreg_einsparung_t2:.2f} CHF")

        print("-" * 128)

        if args.uuid: frontend_json_path = f"/opt/rrd/tmp/ems_linopt_data_{args.uuid}.json"
        else: frontend_json_path = "/opt/rrd/tmp/ems_linopt_data.json"

        web_chart_data = {
            "metadata": {
                "generated_at": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                "resolution_minutes": step_minutes,
                "start_hour": current_hour,
                "start_minute": current_quarter * step_minutes,
                "live_soe_pct": final_soc,
                "efficiency": args.efficiency,
                "rule_uuid": args.uuid if args.uuid else "default"
            },
            "labels": [],
            "limits": {
                "peak_shaving_kw": args.peak_shaving_kw if args.peak_shaving_kw is not None else -1.0,
                "min_soc": args.min_soc,
                "max_soc": args.max_soc
            },
            "series": {
               "pv_kw": [], "consumption_kw": [], "flex_budget_kw": [], "battery_charge_kw": [], "battery_discharge_kw": [],
               "grid_buy_kw": [], "grid_sell_kw": [], "battery_soc_pct": [], "prio_pct": [], "buy_price": [], "sell_price": [],
               "arbitrage_profit": []
            }
        }
        for e in schedule:
            # 1. Berechne, am wievielten Tag wir uns relativ zum Start befinden
            # (0 = Heute, 1 = Morgen (+1d), 2 = Übermorgen (+2d))
            total_steps = start_step_of_day + e['step']
            day_offset = total_steps // steps_per_day
            step_in_day = total_steps % steps_per_day
            display_hour = (step_in_day * step_minutes) // 60
            display_min  = (step_in_day * step_minutes) % 60

            # 2. Generiere den Label-String mit korrekten Tages-Präfixen (+1d, +2d, etc.)
            if day_offset == 0:
                label_str = f"{display_hour:02d}:{display_min:02d}"
            else:
                label_str = f"+{day_offset}d {display_hour:02d}:{display_min:02d}"

            web_chart_data["labels"].append(label_str)
            web_chart_data["series"]["pv_kw"].append(e["pv_kw"])
            web_chart_data["series"]["consumption_kw"].append(e["load_kw"])
            web_chart_data["series"]["flex_budget_kw"].append(e["flex_kw"])
            web_chart_data["series"]["battery_charge_kw"].append(e["charge_kw"])
            web_chart_data["series"]["battery_discharge_kw"].append(e["discharge_kw"])
            web_chart_data["series"]["grid_buy_kw"].append(e["grid_buy_kw"])
            web_chart_data["series"]["grid_sell_kw"].append(e["grid_sell_kw"])
            web_chart_data["series"]["battery_soc_pct"].append(e["expected_soc_pct"])
            web_chart_data["series"]["prio_pct"].append(e["prio_pct"])
            web_chart_data["series"]["buy_price"].append(e["buy_p"])
            web_chart_data["series"]["sell_price"].append(e["sell_p"])
            web_chart_data["series"]["arbitrage_profit"].append(e["cashflow"])

        try:
            # 1. Temporären Pfad im gleichen Verzeichnis definieren (.tmp)
            tmp_json_path = frontend_json_path + ".tmp"

            # 2. Zuerst vollständig in die temporäre Datei schreiben
            with open(tmp_json_path, 'w', encoding='utf-8') as f:
                json.dump(web_chart_data, f, indent=2)

            # 3. Datei atomar umbenennen (Überschreibt das alte .json blitzschnell im Dateisystem)
            os.replace(tmp_json_path, frontend_json_path)

        except Exception as e:
            syslog.syslog(syslog.LOG_ERR, f"Fehler beim Schreiben des Web-Chart-JSON: {e}")
            # Zur Sicherheit aufräumen, falls das Schreiben im .tmp fehlschlug
            if os.path.exists(tmp_json_path):
                try: os.remove(tmp_json_path)
                except: pass

        except Exception as e: syslog.syslog(syslog.LOG_ERR, f"Fehler beim Schreiben des Web-Chart-JSON: {e}")
    else:
        print("Optimierung fehlgeschlagen.")

if __name__ == "__main__":
    try:
        main()
    except TarifFehler as e:
        sys.exit(f"Fehler in tarifs.yaml: {e}")
