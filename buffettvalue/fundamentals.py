"""Point-in-time Buffett quality ratios from provenance-complete SEC facts.

This module computes descriptive research metrics only. It never creates a
screen signal, PAPER position, or execution instruction.
"""
from datetime import date, timedelta
from math import isfinite
import re

from .sec import (summarize, net_debt, NET_DEBT_TAGS, ADDITIONAL_DEBT_TAGS,
                  RECONCILED_DEBT_TAGS, UNMODELED_DEBT_TAGS)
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


def _period_rows(document, tags, unit, cutoff, forms=FORMS, duration=(330, 380)):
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
            if row.get("form") not in forms:
                continue
            try:
                start = date.fromisoformat(row["start"])
                end = date.fromisoformat(row["end"])
                filed = date.fromisoformat(row["filed"])
                value = row["val"]
            except (KeyError, TypeError, ValueError):
                continue
            if not duration[0] <= (end-start).days <= duration[1] or filed < end or filed > cutoff or end > cutoff:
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


def _latest_equity(document, period_end, accession, filed, tags=EQUITY_TAGS):
    facts = document.get("facts", {}).get("us-gaap", {})
    candidates = []
    for tag in tags:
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


def _invested_capital(document, end, accession, filed):
    """Match both balance sheet endpoints to the income statement accession."""
    gaap = document["facts"].get("us-gaap", {})
    period = end.isoformat()
    scoped = {}
    for tag in (NET_DEBT_TAGS + ADDITIONAL_DEBT_TAGS + tuple(RECONCILED_DEBT_TAGS)
                + UNMODELED_DEBT_TAGS):
        entry = gaap.get(tag, {})
        rows = [r for r in entry.get("units", {}).get("USD", [])
                if isinstance(r, dict) and r.get("end") == period
                and r.get("filed") == filed.isoformat() and r.get("accn") == accession
                and r.get("form") in FORMS]
        if rows:
            scoped[tag] = {"units": {"USD": rows}}
    # For this metric use only the separately identified parent equity.
    # Consolidated equity including non-controlling interests has another scope.
    equity = _latest_equity(document, end, accession, filed, tags=("StockholdersEquity",))
    if equity is None or equity <= 0:
        return None
    debt = net_debt({"facts": {"us-gaap": scoped}}, filed)
    if debt["status"] != "AVAILABLE" or debt["accession"] != accession:
        return None
    capital = equity + debt["value_usd"]
    return capital if isfinite(capital) and capital > 0 else None


def _roic(document, period, accession, filed, operating_income, tax_rows):
    tax, pretax = (rows.get(period, {}) for rows in tax_rows)
    if any(row.get("status") != "AVAILABLE" or row["accession"] != accession
           or row["filed"] != filed for row in (tax, pretax)):
        return None
    if pretax["value"] <= 0 or not 0 <= tax["value"] <= pretax["value"]:
        return None
    first = _invested_capital(document, period[0] - timedelta(days=1), accession, filed)
    last = _invested_capital(document, period[1], accession, filed)
    if first is None or last is None:
        return None
    result = operating_income * (1 - tax["value"] / pretax["value"]) / ((first + last) / 2)
    return result if isfinite(result) else None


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

    selected = {name: _period_rows(document, tags, "USD", cutoff)
                for name, tags in FLOW_TAGS.items()}
    tax_rows = [_period_rows(document, (tag,), "USD", cutoff) for tag in (
        "IncomeTaxExpenseBenefit",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    )]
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
        # The opening balance is the day before this fiscal year, even
        # when another year's income statement is incomplete.
        prior_equity = _latest_equity(document, period[0] - timedelta(days=1),
                                      item["accession"], date.fromisoformat(item["filed"]))
        item["roic"] = _roic(document, period, item["accession"], next(iter(filed_dates)),
                             income, tax_rows)
        conversion = fcf["operating_cash_flow_usd"] / net_income if net_income > 0 else None
        item["cash_conversion"] = conversion if conversion is None or isfinite(conversion) else None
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
        "quarterly": quarterly_margins(document, cutoff),
        "newest_input_period_end": newest_input_period.isoformat() if newest_input_period else None,
        "fcf_resilience": score,
        "paper_eligible": False, "signal_generated": False,
        "reason": None if latest else "NO_COMPLETE_SAME_FILING_ANNUAL_FACT_SET",
    }


def quarterly_margins(document, cutoff):
    """Standalone 10-Q flows only. Never infer a quarter by subtracting YTD totals."""
    rows = [_period_rows(document, tags, "USD", cutoff, {"10-Q", "10-Q/A"}, (75, 105))
            for tags in FLOW_TAGS.values()]
    periods = set.union(*(set(series) for series in rows))
    if not periods:
        return None
    latest_end = max(period[1] for period in periods)
    latest = [period for period in periods if period[1] == latest_end]
    if len(latest) != 1:
        return None
    period = latest[0]
    metrics = [series.get(period, {}) for series in rows]
    if (any(row.get("status") != "AVAILABLE" for row in metrics)
            or len({(row["accession"], row["filed"]) for row in metrics}) != 1):
        return None
    operating, revenue, net = (row["value"] for row in metrics)
    if revenue <= 0 or not all(isfinite(x/revenue) for x in (operating, net)):
        return None
    return dict(period_start=period[0].isoformat(), period_end=period[1].isoformat(),
                filed=metrics[0]["filed"].isoformat(), accession=metrics[0]["accession"],
                revenue_usd=revenue, operating_margin=operating/revenue, net_margin=net/revenue)
