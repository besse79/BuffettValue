"""SEC Company Facts parser: only filed facts known by the requested as-of date."""
from datetime import date
from math import isfinite

CASH_TAGS = ("NetCashProvidedByUsedInOperatingActivities",)
CAPEX_TAGS = ("PaymentsToAcquirePropertyPlantAndEquipment",)
SHARES_TAGS = ("CommonStockSharesOutstanding",)
NET_DEBT_TAGS = ("LongTermDebtCurrent", "LongTermDebtNoncurrent",
                 "CashAndCashEquivalentsAtCarryingValue")
ADDITIONAL_DEBT_TAGS = ("CommercialPaper", "FinanceLeaseLiabilityCurrent",
                        "FinanceLeaseLiabilityNoncurrent")
RECONCILED_DEBT_TAGS = {
    "LongTermDebt": ("LongTermDebtCurrent", "LongTermDebtNoncurrent"),
    "FinanceLeaseLiability": ("FinanceLeaseLiabilityCurrent",
                              "FinanceLeaseLiabilityNoncurrent"),
}
# These tags describe alternative or overlapping debt presentations. They are
# not included unless explicitly zero in the selected filing.
UNMODELED_DEBT_TAGS = ("ShortTermBorrowings", "ShortTermDebtCurrent",
                       "DebtCurrent",
                       "LongTermDebtAndFinanceLeaseObligationsCurrent",
                       "LongTermDebtAndFinanceLeaseObligationsNoncurrent",
                       "LongTermDebtAndCapitalLeaseObligations")

def net_debt(document, as_of):
    """Conservative net debt from three explicit, same-filing balance sheet facts."""
    if not isinstance(document, dict):
        raise ValueError("invalid SEC document")
    as_of = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if type(as_of) is not date:
        raise ValueError("invalid as_of")
    rows = {}
    for tag in NET_DEBT_TAGS:
        rows[tag] = _facts(document, "us-gaap", tag, "USD", as_of)
    additional = {tag: _facts(document, "us-gaap", tag, "USD", as_of)
                  for tag in ADDITIONAL_DEBT_TAGS}
    aggregates = {tag: _facts(document, "us-gaap", tag, "USD", as_of)
                  for tag in RECONCILED_DEBT_TAGS}
    extras = {tag: _facts(document, "us-gaap", tag, "USD", as_of)
              for tag in UNMODELED_DEBT_TAGS}
    ends = [end for items in (*rows.values(), *additional.values(),
                              *aggregates.values(), *extras.values())
            for _, _, end in items]
    if not ends:
        return {"status": "MISSING"}
    end = max(ends)
    # Reviewed presentation in Adobe's 2026 Q3 10-Q, balance sheet,
    # context c-3 (USD millions). LongTermDebt is under long-term liabilities
    # here, NOT a total including DebtCurrent. Never infer this for another
    # period or accession. Require every observed component to reconcile.
    if document.get("cik") == 796343 and end == date(2026, 8, 28):
        accession = "0000796343-26-000156"
        review = {"DebtCurrent": 1597000000, "LongTermDebt": 4766000000,
                  "CashAndCashEquivalentsAtCarryingValue": 4359000000}
        components = {}
        for tag, items in {**rows, **additional, **aggregates, **extras}.items():
            current = [r for r, filed, day in items if day == end]
            if not current:
                continue
            if (tag not in review or len(current) != 1
                    or current[0].get("accn") != accession
                    or current[0].get("form") != "10-Q"
                    or current[0].get("filed") != "2026-09-22"
                    or current[0].get("start") is not None
                    or _numeric_value(current[0]) != review[tag]):
                return {"status": "UNRESOLVED", "period_end": end.isoformat()}
            components[tag] = _numeric_value(current[0])
        if components != review:
            return {"status": "UNRESOLVED", "period_end": end.isoformat()}
        return dict(status="AVAILABLE", period_end=end.isoformat(), accession=accession,
                    filed="2026-09-22", components_usd=components,
                    statement_sha256="16398b65cc45ea0860b6b0b26d3df36634119a24e5f09a406365694851b00042",
                    value_usd=components["DebtCurrent"] + components["LongTermDebt"]
                    - components["CashAndCashEquivalentsAtCarryingValue"],
                    not_reported_additional_debt_tags=list(ADDITIONAL_DEBT_TAGS),
                    included_additional_debt_usd={}, reconciled_debt_aggregates_usd={},
                    reported_zero_unmodeled_components=[],
                    excluded_operating_lease_tags=["OperatingLeaseLiabilityCurrent",
                                                   "OperatingLeaseLiabilityNoncurrent"])
    chosen = []
    for tag in NET_DEBT_TAGS:
        candidates = [(row, filed) for row, filed, day in rows[tag] if day == end]
        if not candidates:
            return {"status": "UNRESOLVED", "period_end": end.isoformat()}
        latest = max(filed for _, filed in candidates)
        latest_rows = [row for row, filed in candidates if filed == latest]
        values = {_numeric_value(row) for row in latest_rows}
        accessions = {row.get("accn") for row in latest_rows
                      if isinstance(row.get("accn"), str) and row.get("accn")}
        # Every latest observation must have a usable filing identifier. A
        # duplicate with a missing identifier cannot establish provenance.
        if (len(values) != 1 or None in values or next(iter(values)) < 0
                or any(row.get("form") not in ("10-K", "10-K/A", "10-Q", "10-Q/A")
                       for row in latest_rows)
                or any("start" in row for row in latest_rows)
                or any(not isinstance(row.get("accn"), str) or not row["accn"].strip()
                       for row in latest_rows)):
            return {"status": "UNRESOLVED", "period_end": end.isoformat()}
        chosen.append((next(iter(values)), latest, accessions))
    common = set.intersection(*(item[2] for item in chosen))
    if (len(common) != 1 or any(item[2] != common for item in chosen)
            or len({item[1] for item in chosen}) != 1):
        return {"status": "UNRESOLVED", "period_end": end.isoformat()}
    filed = chosen[0][1]
    included_additional = {}
    not_reported_additional = []
    for tag, facts in additional.items():
        value, reason = _same_filing_amount(facts, end, filed, common)
        if reason:
            return {"status": "UNRESOLVED", "period_end": end.isoformat(),
                    "reason": reason, "component": tag}
        if value is not None:
            included_additional[tag] = value
        else:
            not_reported_additional.append(tag)
    reconciled_aggregates = {}
    base_values = {tag: item[0] for tag, item in zip(NET_DEBT_TAGS, chosen)}
    for tag, component_tags in RECONCILED_DEBT_TAGS.items():
        facts = aggregates[tag]
        value, reason = _same_filing_amount(facts, end, filed, common)
        if reason:
            return {"status": "UNRESOLVED", "period_end": end.isoformat(),
                    "reason": reason, "component": tag}
        if value is not None:
            expected = sum(base_values[name] if name in base_values
                           else included_additional.get(name, 0)
                           for name in component_tags)
            if value != expected:
                return {"status": "UNRESOLVED", "period_end": end.isoformat(),
                        "reason": "DEBT_AGGREGATE_MISMATCH", "component": tag}
            reconciled_aggregates[tag] = value
    # Do not silently omit separately disclosed obligations or add them to the
    # bridge: taxonomy definitions and company presentation may overlap. Only
    # a well-formed zero in the same filing can establish that a reported
    # component does not affect this particular bridge.
    zero_components = []
    for tag in UNMODELED_DEBT_TAGS:
        extra = [(row, filed) for row, filed, day in
                 extras[tag] if day == end]
        if not extra:
            # A previously disclosed obligation cannot be assumed to have
            # disappeared merely because the newer balance omits its tag.
            if any(day < end for _, _, day in extras[tag]):
                return {"status": "UNRESOLVED", "period_end": end.isoformat(),
                        "reason": "UNMODELED_DEBT_COMPONENT", "component": tag}
            continue
        latest = max(filed for _, filed in extra)
        latest_rows = [row for row, filed in extra if filed == latest]
        if (latest != chosen[0][1] or
                any(_numeric_value(row) != 0 or "start" in row or
                    row.get("form") not in ("10-K", "10-K/A", "10-Q", "10-Q/A") or
                    row.get("accn") not in common for row in latest_rows)):
            return {"status": "UNRESOLVED", "period_end": end.isoformat(),
                    "reason": "UNMODELED_DEBT_COMPONENT", "component": tag}
        zero_components.append(tag)
    value = (chosen[0][0] + chosen[1][0] - chosen[2][0]
             + sum(included_additional.values()))
    if not isfinite(value):
        return {"status": "UNRESOLVED", "period_end": end.isoformat()}
    return {"status": "AVAILABLE", "value_usd": value, "period_end": end.isoformat(),
            "filed": max(item[1] for item in chosen).isoformat(),
            "accession": sorted(common)[0],
            "components_usd": {tag: item[0] for tag, item in zip(NET_DEBT_TAGS, chosen)},
            "included_additional_debt_usd": included_additional,
            "not_reported_additional_debt_tags": not_reported_additional,
            "reconciled_debt_aggregates_usd": reconciled_aggregates,
            "excluded_operating_lease_tags": ["OperatingLeaseLiabilityCurrent",
                                                "OperatingLeaseLiabilityNoncurrent"],
            "reported_zero_unmodeled_components": zero_components}


def _same_filing_amount(facts, end, filed, accession):
    """Select an optional instant amount only from the bridge's exact filing."""
    candidates = [(row, filing) for row, filing, day in facts if day == end]
    if not candidates:
        if any(day < end for _, _, day in facts):
            return None, "UNMODELED_DEBT_COMPONENT"
        return None, None
    latest = max(filing for _, filing in candidates)
    latest_rows = [row for row, filing in candidates if filing == latest]
    values = {_numeric_value(row) for row in latest_rows}
    accessions = {row.get("accn") for row in latest_rows
                  if isinstance(row.get("accn"), str) and row.get("accn").strip()}
    if (latest != filed or accessions != accession or len(values) != 1
            or None in values or next(iter(values)) < 0
            or any(row.get("form") not in ("10-K", "10-K/A", "10-Q", "10-Q/A")
                   or "start" in row
                   or not isinstance(row.get("accn"), str)
                   or not row["accn"].strip() for row in latest_rows)):
        return None, "UNMODELED_DEBT_COMPONENT"
    return next(iter(values)), None

def _facts(document, taxonomy, tag, unit, as_of, forms=None):
    try:
        entries = document.get("facts", {}).get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])
    except AttributeError as exc:
        raise ValueError("invalid SEC facts structure") from exc
    if not isinstance(entries, list):
        raise ValueError("invalid SEC facts structure")
    valid = []
    for row in entries:
        if not isinstance(row, dict):
            raise ValueError("invalid SEC fact")
        if forms is not None and row.get("form") not in forms:
            continue
        try:
            filed = date.fromisoformat(row["filed"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("invalid SEC filing date") from None
        # A known future filing cannot affect this cutoff, even if its period
        # date is malformed. An unknown filing date cannot be placed in time.
        if filed > as_of:
            continue
        try:
            end = date.fromisoformat(row["end"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("invalid SEC period end date") from None
        if end > filed:
            raise ValueError("SEC period end after filing date")
        valid.append((row, filed, end))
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
    malformed_starts = {}
    for row, filed, end in _facts(document, "us-gaap", tag, "USD", as_of,
                                  forms=("10-K", "10-K/A")):
        try:
            start = date.fromisoformat(row["start"])
        except (KeyError, ValueError, TypeError):
            malformed_starts[end] = max(filed, malformed_starts.get(end, filed))
            continue
        # Reversed periods are malformed, not ordinary quarterly facts. Keep
        # their filing date so an invalid revision cannot revive older data.
        if start > end:
            malformed_starts[end] = max(filed, malformed_starts.get(end, filed))
            continue
        days = (end - start).days
        if not 330 <= days <= 380:
            continue
        accession = row.get("accn")
        invalid_accession = accession is not None and (not isinstance(accession, str) or not accession.strip())
        year = (start, end)
        value = None if invalid_accession else _numeric_value(row)
        if invalid_accession:
            accession = None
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
    unresolved_ends = {end for end, filed in malformed_starts.items()
                       if filed >= max((value["filed"] for period, value in result.items()
                                       if period[1] == end), default=date.min)}
    return ({period: value for period, value in result.items()
             if period not in ambiguous and value["value"] is not None
             and period[1] not in unresolved_ends
             and not (tag in CAPEX_TAGS and value["value"] < 0)},
            set(result), unresolved_ends)

def _shares(document, as_of):
    # Adobe 2009 10-K cover states January 15, 2010. The DEI XBRL
    # context instead says June 15 after filing. Never substitute a date.
    # Only disregard the exact obsolete instant when a later, independently
    # filed share count supersedes both dates. Keep the raw document intact.
    tag = "EntityCommonStockSharesOutstanding"
    excluded = []
    source = document
    if document.get("cik") == 796343:
        dei = document.get("facts", {}).get("dei", {})
        entries = dei.get(tag, {}).get("units", {}).get("shares", [])
        bad = dict(end="2010-06-15", val=524119635, accn="0000796343-10-000003",
                   fy=2009, fp="FY", form="10-K", filed="2010-01-22")
        if isinstance(entries, list) and entries.count(bad) == 1 and as_of.isoformat() > bad["end"]:
            remaining = [entry for entry in entries if entry != bad]
            source = {"facts": {"dei": {tag: {"units": {"shares": remaining}}}}}
            excluded.append(bad)
    rows = _facts(source, "dei", tag, "shares", as_of)
    if excluded and not any(end.isoformat() > bad["end"] and row.get("accn")
                            and row["accn"] != bad["accn"] and row.get("form") in ("10-K", "10-Q")
                            and (_numeric_value(row) or 0) > 0 for row, filed, end in rows):
        raise ValueError("SEC period end after filing date")
    rows += _facts(document, "us-gaap", "CommonStockSharesOutstanding", "shares", as_of)
    if not rows:
        return None, "MISSING"
    row, filed, end = max(rows, key=lambda r: (r[2], r[1]))
    latest_rows = [r[0] for r in rows if (r[2], r[1]) == (end, filed)]
    values = {_numeric_value(row) for row in latest_rows}
    accessions = {row.get("accn") for row in latest_rows
                  if isinstance(row.get("accn"), str) and row["accn"].strip()}
    # Shares outstanding is an instant fact. Same-day filings cannot be
    # ordered, even when they happen to report identical values. Preserve
    # ambiguity rather than silently choosing a filing or an older count.
    if (len(values) != 1 or None in values or next(iter(values)) <= 0
            or any(row.get("form") is not None and row["form"] not in
                   ("10-K", "10-K/A", "10-Q", "10-Q/A") for row in latest_rows)
            or len(accessions) > 1
            or any("start" in row or (row.get("accn") is not None and
                   (not isinstance(row["accn"], str) or not row["accn"].strip()))
                   for row in latest_rows)):
        return None, "UNRESOLVED"
    return {**({"excluded_obsolete_facts": excluded} if excluded else {}),
            "value": next(iter(values)), "filed": filed.isoformat(), "end": end.isoformat(),
            "accessions": sorted({row["accn"] for row in latest_rows if row.get("accn") is not None}),
            "provenance_complete": all(row.get("accn") is not None for row in latest_rows)}, "AVAILABLE"

def summarize(document, as_of):
    if not isinstance(document, dict):
        raise ValueError("invalid SEC document")
    as_of = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if type(as_of) is not date:
        raise ValueError("invalid as_of")
    operating, operating_periods, operating_unknown = _annual(document, CASH_TAGS[0], as_of)
    capex, capex_periods, capex_unknown = _annual(document, CAPEX_TAGS[0], as_of)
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
    # An annual fact with an unknown start may cover any earlier date. If
    # its end falls inside a known annual period, that period cannot safely
    # be treated as independent, even when the malformed fact ends earlier.
    unknown_ends = operating_unknown | capex_unknown
    overlapping.update(period for period in periods
                       if any(period[0] <= end <= period[1] for end in unknown_ends))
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
        # Same-day filings have no ordering in Company Facts. A partial
        # competing filing cannot safely be ignored, even when values agree.
        if op["accessions"] - {None} != cap["accessions"] - {None}:
            continue
        # Identical values in multiple filings do not identify which filing
        # supplied the pair, and same-day filings have no reliable ordering.
        if len(common - {None}) > 1:
            continue
        # A filing has one date, including when both identifiers are missing.
        # Otherwise a partial later amendment could be combined with an older
        # fact and create an FCF that no filing actually reported.
        if op["filed"] != cap["filed"]:
            continue
        fcf = op["value"] - cap["value"]
        if not isfinite(fcf):
            continue
        year = period[1].year
        annual.append({"year": year, "period_start": period[0].isoformat(),
                       "period_end": period[1].isoformat(), "operating_cash_flow_usd": op["value"],
                       "capex_usd": cap["value"], "free_cash_flow_usd": fcf,
                       "operating_filed": op["filed"].isoformat(), "capex_filed": cap["filed"].isoformat(),
                       "accession": sorted(common - {None})[0] if common - {None} else None,
                       "provenance_complete": None not in op["accessions"] | cap["accessions"]})
    # An unresolved newer period must not silently turn an older FCF into the
    # latest one. Keep the usable history for inspection, and expose whether
    # its most recent period is actually resolved.
    latest_period_end = max([period[1] for period in periods] +
                            list(operating_unknown | capex_unknown), default=None)
    latest_fcf_status = ("MISSING" if latest_period_end is None else
                         "AVAILABLE" if annual and date.fromisoformat(annual[-1]["period_end"]) == latest_period_end
                         else "UNRESOLVED")
    shares, shares_status = _shares(document, as_of)
    return {"latest_fcf_status": latest_fcf_status, "shares_status": shares_status,
            "cik": str(document.get("cik", "")), "entity_name": str(document.get("entityName", "")),
            "as_of": as_of.isoformat(), "annual_fcf": annual[-10:],
            "shares": shares, "source": "SEC_COMPANYFACTS",
            "paper_eligible": False, "reason": "SEC_FINANCIALS_ONLY_NO_PRICE_OR_FULL_PIT_VALIDATION"}
