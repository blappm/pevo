"""Tariff-document builders and the price-lookup call shared by the unit tests.

A module with its own name, so test files do not import from one another
(which only works in pytest's default import mode).
"""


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
