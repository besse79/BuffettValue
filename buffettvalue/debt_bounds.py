"""Conservative debt sensitivity for unresolved, on-balance-sheet US GAAP debt.

These diagnostics never replace a missing component or yield a point valuation.
"""
from datetime import date, timedelta
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from math import isfinite
import re

from .valuation import MIN_MARGIN_OF_SAFETY
from .sec import summarize

CURRENT = "LongTermDebtCurrent"
NONCURRENT = "LongTermDebtNoncurrent"
TOTAL = "LongTermDebt"
CASH = "CashAndCashEquivalentsAtCarryingValue"
EQUITY = "StockholdersEquity"
CONSOLIDATED = "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"
GROSS = "DebtLongtermAndShorttermCombinedAmount"
BALANCE = ("Assets", "LiabilitiesAndStockholdersEquity", "Liabilities", "LiabilitiesCurrent",
           "LiabilitiesNoncurrent", EQUITY, CONSOLIDATED, CURRENT, NONCURRENT, TOTAL, CASH,
           GROSS, "DebtCurrent", "ShortTermBorrowings", "CommercialPaper",
           "FinanceLeaseLiability", "FinanceLeaseLiabilityCurrent", "FinanceLeaseLiabilityNoncurrent",
           "LongTermDebtAndCapitalLeaseObligations")
REASONS = {"DEBT_UNMODELED_DEBT_COMPONENT", "DEBT_AGGREGATE_MISMATCH"}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _document(directory, issuer):
    from .coverage import instant
    meta = issuer["facts"]
    digest = meta["sha256"]
    _require(re.fullmatch("[a-f0-9]{64}", digest), "INVALID_DOCUMENT_DIGEST")
    observed = instant(meta["observed_at"])
    _require(observed <= instant(issuer["observed"]), "RECEIPT_MISMATCH")
    _require(meta["url"] == f'https://data.sec.gov/api/xbrl/companyfacts/CIK{issuer["cik"]:010d}.json',
             "SEC_SOURCE_MISMATCH")
    source = directory / observed.date().isoformat() / (digest + ".gz")
    with gzip.open(source, "rb") as stream:
        raw = stream.read(20_000_001)
    _require(len(raw) <= 20_000_000 and sha256(raw).hexdigest() == digest, "DOCUMENT_MISMATCH")
    doc = json.loads(raw)
    for source_cik in (doc["cik"], meta["cik"]):
        _require(type(source_cik) in (str, int) and re.fullmatch("[0-9]{1,10}", str(source_cik))
                 and int(source_cik) == issuer["cik"], "SEC_IDENTITY_MISMATCH")
    return doc


def _instant_values(doc, issuer, end, session):
    from .coverage import ACCESSION, instant
    grouped = {}
    seen = set()
    for tag in BALANCE:
        units = doc["facts"]["us-gaap"].get(tag, {}).get("units", {})
        for unit, entries in units.items():
            for record in entries:
                if record.get("form") not in {"10-K", "10-K/A", "10-Q", "10-Q/A"}:
                    continue
                filed = date.fromisoformat(record["filed"])
                if filed >= session:
                    continue
                period = date.fromisoformat(record["end"])
                if period < end:
                    continue
                accession = record["accn"]
                filing = issuer["timeline"].get(accession)
                _require(ACCESSION.fullmatch(accession) and filing
                         and filing["day"] == record["filed"] and filing["form"] == record["form"],
                         "UNMATCHED_FILING")
                accepted = instant(filing["accepted"])
                if accepted.date() >= session:
                    continue
                _require(accepted <= instant(issuer["facts"]["observed_at"]) and end == period <= filed,
                         "PERIOD_OR_ACCEPTANCE_MISMATCH")
                _require(unit == "USD" and "start" not in record, "INVALID_UNIT_OR_DURATION")
                amount = record["val"]
                _require(type(amount) in (float, int) and isfinite(amount), "INVALID_AMOUNT")
                seen.add(accession)
                grouped.setdefault(tag, set()).add(Decimal(str(amount)))
    _require(len(seen) == 1, "MISSING_OR_COMPETING_ACCESSIONS")
    _require(all(len(group) == 1 for group in grouped.values()), "AMBIGUOUS_INSTANT")
    values = {tag: next(iter(group)) for tag, group in grouped.items()}
    _require(all(v >= 0 for k, v in values.items() if k not in (EQUITY, CONSOLIDATED)),
             "NEGATIVE_BALANCE")
    return values, seen.pop()


def _bounds(values):
    """Bound gross carrying amounts by disjoint maturities and consolidated liabilities."""
    _require(all(tag in values for tag in (CURRENT, NONCURRENT, CASH, "Assets",
                 "LiabilitiesAndStockholdersEquity", "LiabilitiesCurrent")), "MISSING_BALANCE")
    assets, current = values["Assets"], values["LiabilitiesCurrent"]
    _require(assets == values["LiabilitiesAndStockholdersEquity"] and values[CASH] <= assets,
             "BALANCE_MISMATCH")
    liabilities = values.get("Liabilities")
    noncurrent = values.get("LiabilitiesNoncurrent")
    if noncurrent is not None:
        _require(liabilities is None or liabilities == current + noncurrent, "LIABILITY_TOTAL_MISMATCH")
        liabilities = current + noncurrent
    _require(liabilities is not None, "MISSING_LIABILITY_TOTAL")
    equity = values.get(CONSOLIDATED, values.get(EQUITY))
    _require(equity is not None and assets == liabilities + equity, "EQUITY_SCOPE_UNRESOLVED")
    # All other tags may overlap. Only sum the two disjoint maturities.
    minimum = values[CURRENT] + values[NONCURRENT]
    _require(TOTAL not in values or values[TOTAL] == minimum, "LONG_TERM_AGGREGATE_MISMATCH")
    _require(GROSS not in values or minimum <= values[GROSS] <= liabilities, "GROSS_SCOPE_UNRESOLVED")
    _require(all(values.get(k, 0) <= current for k in (
        CURRENT, "DebtCurrent", "ShortTermBorrowings", "CommercialPaper", "FinanceLeaseLiabilityCurrent"))
        and all(values.get(k, 0) <= liabilities-current for k in (
            NONCURRENT, "FinanceLeaseLiabilityNoncurrent", "LongTermDebtAndCapitalLeaseObligations")),
        "MATURITY_SCOPE_MISMATCH")
    _require(values.get("DebtCurrent", values[CURRENT]) >= values[CURRENT]
             and values.get("FinanceLeaseLiability", 0) <= liabilities, "COMPONENT_SCOPE_MISMATCH")
    if "DebtCurrent" in values:
        _require(all(values.get(k, 0) <= values["DebtCurrent"] for k in (
            "ShortTermBorrowings", "CommercialPaper")), "CURRENT_AGGREGATE_MISMATCH")
    return minimum-values[CASH], liabilities-values[CASH]


def diagnose(directory, issuer, row, session, *, acceptance_only):
    """Preserve every original blocker and never assign a point estimate."""
    from .coverage import sensitivity, instant
    if not REASONS.intersection(row["blockers"]):
        return None
    output = dict(status="EXCLUDED", paper_eligible=False, signal_generated=False,
                  point_valuation=False, component=row["debt"].get("component"))
    if row["scenarios"]:
        return dict(output, reason="ALREADY_REVIEWED")
    if len(row["blockers"]) != 1:
        return dict(output, reason="OTHER_BLOCKERS")
    if not acceptance_only:
        return dict(output, reason="RESEARCH_ONLY")
    _require(row["cik"] == issuer["cik"] and row["companyfacts_sha256"] == issuer["facts"]["sha256"]
             and row["quote"]["cik"] == issuer["cik"] and row["quote"]["date"] == session.isoformat()
             and row["quote"]["currency"] == "USD", "IDENTITY_OR_QUOTE_MISMATCH")
    doc = _document(directory, issuer)
    try:
        raw = summarize(doc, session - timedelta(days=1))
    except ValueError:
        return dict(output, reason="RAW_FACTS_UNRESOLVED")
    if (raw["latest_fcf_status"] != "AVAILABLE" or raw["shares_status"] != "AVAILABLE"
            or raw["annual_fcf"][-1] != row["fcf"] or raw["shares"] != row["shares"]):
        return dict(output, reason="RAW_FCF_OR_SHARES_MISMATCH")
    end = date.fromisoformat(row["debt"]["period_end"])
    if not 0 <= (session-end).days <= 180:
        return dict(output, reason="STALE_DEBT")
    try:
        values, accession = _instant_values(doc, issuer, end, session)
        filing = issuer["timeline"][accession]
        output.update(accession=accession, end=end.isoformat(), filed=filing["day"],
                      accepted=instant(filing["accepted"]).isoformat(), observed=issuer["observed"],
                      components_usd={k: str(v) for k, v in values.items()},
                      component_present=output["component"] in values)
        if all(k in values for k in (TOTAL, CURRENT, NONCURRENT)):
            output["long_term_delta_usd"] = str(values[TOTAL]-values[CURRENT]-values[NONCURRENT])
        if "DEBT_AGGREGATE_MISMATCH" in row["blockers"]:
            return dict(output, reason="CONFLICTING_AGGREGATE")
        low, high = _bounds(values)
    except ValueError as exc:
        return dict(output, reason=str(exc))

    args = row["shares"]["value"], row["quote"]["close"]
    fcf = row["fcf"]["free_cash_flow_usd"]
    floor = sensitivity(fcf, float(high), *args)
    ceiling = sensitivity(fcf, float(low), *args)
    interval = {}
    for key in floor:
        lo, hi = floor[key]["intrinsic_per_share"], ceiling[key]["intrinsic_per_share"]
        _require(lo <= hi, "INVALID_INTERVAL")
        # A nonpositive intrinsic never has a meaningful margin. Compare values
        # directly and leave any nonpositive endpoint margin unreported.
        interval[key] = dict(intrinsic_floor_usd=lo, intrinsic_ceiling_usd=hi,
                             margin_floor=floor[key]["margin_of_safety"],
                             margin_ceiling=ceiling[key]["margin_of_safety"],
                             below_required_margin_even_at_ceiling=(
                                 hi*(1-MIN_MARGIN_OF_SAFETY) < row["quote"]["close"]))
    return dict(output, status="BOUNDED_RESEARCH_ONLY",
                gross_debt_floor_usd=str(low + values[CASH]),
                gross_debt_ceiling_usd=str(high + values[CASH]), net_debt_floor_usd=str(low),
                net_debt_ceiling_usd=str(high), sensitivity=interval)
