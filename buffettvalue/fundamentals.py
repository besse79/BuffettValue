"""Point-in-time Buffett quality ratios from provenance-complete SEC facts.

This module computes descriptive research metrics only. It never creates a
screen signal, PAPER position, or execution instruction.
"""
from datetime import date, timedelta
from math import isfinite
import re

from .sec import summarize
from .research import quality_score

FLOW_TAGS = {
    "operating_income": ("OperatingIncomeLoss",),
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax",
                "SalesRevenueNet", "Revenues"),
    "net_income": ("NetIncomeLoss",),
}
EQUITY_TAGS = ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
FORMS = {"10-K", "10-K/A"}
_ACCESSION = re.compile(r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")


def _annual_rows(document, tags, unit, cutoff):
    """Return latest per-period facts; same-day filing ambiguity stays unresolved."""
    facts = document.get("facts", {}).get("us-gaap", {})
    rows_by_period = {}
    for tag in tags:
        entries = facts.get(tag, {}).get("units", {}).get(unit, [])
        if not isinstance(entries, list):
            raise ValueError("invalid SEC fact units")
        for row in entries:
            if not isinstance(row, dict):
                raise ValueError("invalid SEC fact row")
            if row.get("form") not in FORMS:
                continue
            try:
                start = date.fromisoformat(row["start"])
                end = date.fromisoformat(row["end"])
                filed = date.fromisoformat(row["filed"])
                value = row["val"]
            except (KeyError, TypeError, ValueError):
                continue
            if not 330 <= (end-start).days <= 380 or filed < end or filed > cutoff or end > cutoff:
                continue
            accession = row.get("accn")
            if not isinstance(accession, str) or not _ACCESSION.fullmatch(accession):
                accession = None
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value)):
                value = None
            rows_by_period.setdefault((start, end), []).append(
                (filed, accession, None if value is None else float(value), tag))

    selected = {}
    for period, rows in rows_by_period.items():
        latest_filed = max(item[0] for item in rows)
        latest = [item for item in rows if item[0] == latest_filed]
        accessions = {item[1] for item in latest}
        values = {item[2] for item in latest}
        if (len(accessions) != 1 or None in accessions or len(values) != 1
                or None in values):
            selected[period] = {"status": "UNRESOLVED", "filed": latest_filed}
            continue
        selected[period] = {"status": "AVAILABLE", "filed": latest_filed,
                            "accession": next(iter(accessions)), "value": next(iter(values)),
                            "tags": sorted({item[3] for item in latest})}
    return selected


def _latest_equity(document, period_end, accession, filed):
    facts = document.get("facts", {}).get("us-gaap", {})
    candidates = []
    for tag in EQUITY_TAGS:
        entries = facts.get(tag, {}).get("units", {}).get("USD", [])
        if not isinstance(entries, list):
            return None
        for row in entries:
            if (isinstance(row, dict) and row.get("form") in FORMS
                    and row.get("end") == period_end.isoformat()
                    and row.get("accn") == accession and row.get("filed") == filed.isoformat()
                    and "start" not in row):
                value = row.get("val")
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not isfinite(value)):
                    return None
                candidates.append(float(value))
    if not candidates or len(set(candidates)) != 1:
        return None
    return candidates[0]


def fundamental_quality(document, as_of):
    """Calculate SEC-backed margins and an existing FCF resilience score.

    Annual income-statement metrics are only combined when their latest filed
    facts share period, filing date and accession. An incomplete/latest
    amendment, missing provenance, or conflicting taxonomy values fails closed.
    """
    cutoff = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if type(cutoff) is not date or (isinstance(as_of, str) and cutoff.isoformat() != as_of):
        raise ValueError("invalid SEC point-in-time cutoff")
    if not isinstance(document, dict) or not isinstance(document.get("facts"), dict):
        raise ValueError("invalid SEC Company Facts document")

    selected = {name: _annual_rows(document, tags, "USD", cutoff)
                for name, tags in FLOW_TAGS.items()}
    fcf_summary = summarize(document, cutoff)
    fcf_rows = {(date.fromisoformat(row["period_start"]), date.fromisoformat(row["period_end"])): row
                for row in fcf_summary["annual_fcf"]}
    all_periods = set.union(*(set(rows) for rows in selected.values()))
    periods = sorted(set.intersection(*(set(rows) for rows in selected.values())))
    annual = []
    for period in periods:
        metric_rows = [selected[name][period] for name in FLOW_TAGS]
        if any(row["status"] != "AVAILABLE" for row in metric_rows):
            continue
        accessions = {row["accession"] for row in metric_rows}
        filed_dates = {row["filed"] for row in metric_rows}
        fcf = fcf_rows.get(period)
        if (len(accessions) != 1 or len(filed_dates) != 1 or fcf is None
                or not fcf.get("provenance_complete") or not fcf.get("accession")
                or fcf["accession"] not in accessions
                or fcf.get("operating_filed") != next(iter(filed_dates)).isoformat()
                or fcf.get("capex_filed") != next(iter(filed_dates)).isoformat()):
            continue
        income, revenue, net_income = (row["value"] for row in metric_rows)
        if revenue <= 0:
            continue
        operating_margin = income / revenue
        net_margin = net_income / revenue
        fcf_margin = fcf["free_cash_flow_usd"] / revenue
        if not all(isfinite(value) for value in (operating_margin, net_margin, fcf_margin)):
            continue
        item = {
            "period_start": period[0].isoformat(), "period_end": period[1].isoformat(),
            "filed": next(iter(filed_dates)).isoformat(), "accession": next(iter(accessions)),
            "revenue_usd": revenue,
            "operating_margin": operating_margin,
            "net_margin": net_margin,
            "fcf_margin": fcf_margin,
            "provenance_complete": True,
        }
        prior = annual[-1] if annual else None
        if prior and period[0] == date.fromisoformat(prior["period_end"]) + timedelta(days=1):
            growth = revenue / prior["revenue_usd"] - 1 if prior["revenue_usd"] > 0 else None
            item["revenue_growth"] = growth if growth is None or isfinite(growth) else None
        else:
            item["revenue_growth"] = None
        prior_equity = None
        if prior is not None:
            prior_equity = _latest_equity(document, date.fromisoformat(prior["period_end"]),
                                          item["accession"], date.fromisoformat(item["filed"]))
        current_equity = _latest_equity(document, period[1], item["accession"],
                                        date.fromisoformat(item["filed"]))
        roe = (net_income / ((prior_equity + current_equity) / 2)
               if prior_equity is not None and current_equity is not None
               and prior_equity > 0 and current_equity > 0 else None)
        item["roe"] = roe if roe is None or isfinite(roe) else None
        annual.append(item)

    fcf_evidence = fcf_summary["annual_fcf"][-5:]
    score = (quality_score(fcf_summary["annual_fcf"])
             if len(fcf_evidence) == 5
             and all(row.get("provenance_complete") and row.get("accession") for row in fcf_evidence)
             else {"score": None, "reason": "INCOMPLETE_FILING_PROVENANCE"})
    newest_input_period = max((period[1] for period in all_periods), default=None)
    latest = (annual[-1] if annual and
              date.fromisoformat(annual[-1]["period_end"]) == newest_input_period else None)
    return {
        "status": "AVAILABLE" if latest else "UNRESOLVED",
        "as_of": cutoff.isoformat(), "source": "SEC_COMPANYFACTS",
        "annual": annual[-5:], "latest": latest,
        "newest_input_period_end": newest_input_period.isoformat() if newest_input_period else None,
        "fcf_resilience": score,
        "paper_eligible": False, "signal_generated": False,
        "reason": None if latest else "NO_COMPLETE_SAME_FILING_ANNUAL_FACT_SET",
    }
