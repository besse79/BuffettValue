"""SEC Company Facts parser: only filed facts known by the requested as-of date."""
from datetime import date
from math import isfinite

CASH_TAGS = ("NetCashProvidedByUsedInOperatingActivities",)
CAPEX_TAGS = ("PaymentsToAcquirePropertyPlantAndEquipment",)
SHARES_TAGS = ("CommonStockSharesOutstanding",)

def _facts(document, taxonomy, tag, unit, as_of):
    entries = document.get("facts", {}).get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])
    valid = []
    for row in entries:
        try:
            filed = date.fromisoformat(row["filed"])
            end = date.fromisoformat(row["end"])
            if filed > as_of or end > filed:
                continue
            valid.append((row, filed, end))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return valid

def _numeric_value(row):
    """Return a finite number, preserving invalid revisions as unresolved."""
    value = row.get("val")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
        return value if isfinite(value) else None
    except (OverflowError, ValueError):
        return None


def _annual(document, tag, as_of):
    result = {}
    ambiguous = set()
    for row, filed, end in _facts(document, "us-gaap", tag, "USD", as_of):
        try:
            start = date.fromisoformat(row["start"])
        except (KeyError, ValueError, TypeError):
            continue
        days = (end - start).days
        if not 330 <= days <= 380:
            continue
        if row.get("form") not in ("10-K", "10-K/A"):
            continue
        accession = row.get("accn")
        if accession is not None and (not isinstance(accession, str) or not accession):
            continue
        year = (start, end)
        value = _numeric_value(row)
        previous = result.get(year)
        if previous is None or (filed, end) > (previous["filed"], previous["end"]):
            result[year] = {"value": value, "filed": filed, "end": end,
                            "accessions": {accession}}
            ambiguous.discard(year)
        elif filed == previous["filed"]:
            if value != previous["value"]:
                ambiguous.add(year)
            else:
                previous["accessions"].add(accession)
    return ({period: value for period, value in result.items()
             if period not in ambiguous and value["value"] is not None
             and not (tag in CAPEX_TAGS and value["value"] < 0)},
            set(result))

def _shares(document, as_of):
    rows = _facts(document, "dei", "EntityCommonStockSharesOutstanding", "shares", as_of)
    rows += _facts(document, "us-gaap", "CommonStockSharesOutstanding", "shares", as_of)
    if not rows:
        return None, "MISSING"
    row, filed, end = max(rows, key=lambda r: (r[2], r[1]))
    values = {_numeric_value(r[0]) for r in rows if (r[2], r[1]) == (end, filed)}
    if len(values) != 1 or None in values or next(iter(values)) <= 0:
        return None, "UNRESOLVED"
    return {"value": next(iter(values)), "filed": filed.isoformat(), "end": end.isoformat()}, "AVAILABLE"

def summarize(document, as_of):
    if not isinstance(document, dict):
        raise ValueError("invalid SEC document")
    as_of = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if type(as_of) is not date:
        raise ValueError("invalid as_of")
    operating, operating_periods = _annual(document, CASH_TAGS[0], as_of)
    capex, capex_periods = _annual(document, CAPEX_TAGS[0], as_of)
    years = sorted(set(operating) & set(capex))
    # Even an unmatched fact can describe a competing version of a fiscal
    # year. Check the union before pairing; otherwise a partial overlapping
    # period silently leaves an apparently valid FCF in the result.
    # Conflicting values cannot produce FCF, but their period still competes
    # with any overlapping fiscal period.
    periods = sorted(operating_periods | capex_periods)
    overlapping = set()
    for index, period in enumerate(periods):
        for other in periods[index + 1:]:
            if other[0] > period[1]:
                break
            overlapping.update((period, other))
    annual = []
    for period in years:
        if period in overlapping:
            continue
        op, cap = operating[period], capex[period]
        # When filing identifiers are supplied, both inputs must come from
        # the same filing. A partial amendment must not silently combine a
        # revised fact with an older filing's other fact.
        common = op["accessions"] & cap["accessions"]
        if not (common - {None}) and not (op["accessions"] == cap["accessions"] == {None}):
            continue
        fcf = op["value"] - cap["value"]
        if not isfinite(fcf):
            continue
        year = period[1].year
        annual.append({"year": year, "period_start": period[0].isoformat(),
                       "period_end": period[1].isoformat(), "operating_cash_flow_usd": op["value"],
                       "capex_usd": cap["value"], "free_cash_flow_usd": fcf,
                       "operating_filed": op["filed"].isoformat(), "capex_filed": cap["filed"].isoformat()})
    # An unresolved newer period must not silently turn an older FCF into the
    # latest one. Keep the usable history for inspection, and expose whether
    # its most recent period is actually resolved.
    latest_period_end = max((period[1] for period in periods), default=None)
    latest_fcf_status = ("MISSING" if latest_period_end is None else
                         "AVAILABLE" if annual and date.fromisoformat(annual[-1]["period_end"]) == latest_period_end
                         else "UNRESOLVED")
    shares, shares_status = _shares(document, as_of)
    return {"latest_fcf_status": latest_fcf_status, "shares_status": shares_status,
            "cik": str(document.get("cik", "")), "entity_name": str(document.get("entityName", "")),
            "as_of": as_of.isoformat(), "annual_fcf": annual[-10:],
            "shares": shares, "source": "SEC_COMPANYFACTS",
            "paper_eligible": False, "reason": "SEC_FINANCIALS_ONLY_NO_PRICE_OR_FULL_PIT_VALIDATION"}
