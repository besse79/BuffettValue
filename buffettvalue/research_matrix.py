"""Issuer-level, independent research metrics. Never used by a trading decision."""
from datetime import date, timedelta
from math import isfinite

from .fundamentals import FLOW_TAGS, FORMS, _period_rows, _latest_equity, _roic
from .sec import CASH_TAGS, CAPEX_TAGS

ANNUAL = ("operating_margin", "net_margin", "fcf_margin", "roe", "roic",
          "revenue_growth", "cash_conversion")
QUARTER = ("operating_margin", "net_margin")
REASONS = {"AVAILABLE", "NO_PERIOD", "AMBIGUOUS_PERIOD", "MISSING_FACT", "CONFLICT",
           "OTHER_FILING", "INVALID_DENOMINATOR", "UNRESOLVED_FCF", "NO_PRIOR_PERIOD",
           "UNRESOLVED_EQUITY", "UNRESOLVED_TAX_OR_CAPITAL", "UNVERIFIED_FILING",
           "INVALID_PERIOD_OR_UNIT"}
TAX = ("IncomeTaxExpenseBenefit",
       "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest")


def _verified(issuer, accession, filed, session, forms):
    from .coverage import instant
    info = issuer["timeline"].get(accession)
    if not info or info["form"] not in forms or info["day"] != filed.isoformat():
        return False
    accepted = instant(info["accepted"])
    return accepted.date() < session and accepted <= instant(issuer["facts"]["observed_at"])


def _reconcile_flows(gaap, series, period, accession, form, filed):
    """Use only the selected filing. Keep evidence private and separate from trading."""
    from decimal import Decimal
    bridges = []

    def fact(tag, interval):
        amounts = set()
        for unit, entries in gaap.get(tag, {}).get("units", {}).items():
            for entry in entries:
                if entry.get("end") != interval[1].isoformat():
                    continue
                if entry.get("accn") != accession:
                    if (entry.get("filed") == filed.isoformat() and entry.get("form") == form
                            and entry.get("start") == interval[0].isoformat()):
                        return None
                    continue
                if not entry.get("start"):
                    return None
                if entry["start"] != interval[0].isoformat():
                    continue
                value = entry.get("val")
                if (entry.get("form") != form or entry.get("filed") != filed.isoformat()
                        or unit != "USD" or type(value) not in (int, float) or not isfinite(value)):
                    return None
                amounts.add(Decimal(str(value)))
        return amounts.pop() if len(amounts) == 1 else None

    def record(metric, interval, amount, tags):
        series[metric][interval] = dict(status="AVAILABLE", filed=filed, accession=accession,
                                        value=float(amount), tags=tags)
        bridges.append(dict(metric=metric, start=str(interval[0]), end=str(interval[1]), tags=tags))

    # ProfitLoss includes minority interests. Require exact agreement with a
    # separately disclosed result attributable to common shareholders.
    income = ["ProfitLoss", "NetIncomeLossAttributableToNoncontrollingInterest",
              "NetIncomeLossAvailableToCommonStockholdersBasic"]
    if period not in series["net_income"]:
        profit, minority, common = (fact(tag, period) for tag in income)
        if None not in (profit, minority, common) and profit - minority == common:
            record("net_income", period, common, income)

    # A contract subtotal alone cannot identify consolidated sales. Reconcile
    # reported total revenue to an independent expense and profit equation.
    contract = "RevenueFromContractWithCustomerExcludingAssessedTax"
    for interval, row in series["revenue"].items():
        if interval != period and interval[1] != period[0]-timedelta(days=1):
            continue
        if row["filed"] != filed or row["status"] != "UNRESOLVED":
            continue
        start, end = map(str, interval)
        if any(e.get("accn") != accession or unit != "USD" or tag == "SalesRevenueNet"
               for tag in FLOW_TAGS["revenue"]
               for unit, entries in gaap.get(tag, {}).get("units", {}).items() for e in entries
               if e.get("start") == start and e.get("end") == end and e.get("filed") == filed.isoformat()
               and e.get("form") in (FORMS | {"10-Q", "10-Q/A"})):
            continue
        total, subset = fact("Revenues", interval), fact(contract, interval)
        if total is None or subset is None or not 0 <= subset < total:
            continue
        matches = []
        for profit, expense in (("OperatingIncomeLoss", "CostsAndExpenses"),
                                ("GrossProfit", "CostOfRevenue"),
                                ("GrossProfit", "CostOfGoodsAndServicesSold")):
            result, cost = fact(profit, interval), fact(expense, interval)
            if result is not None and cost is not None:
                if result + cost != total or cost < 0:
                    matches.clear()
                    break
                matches.extend([profit, expense])
        if matches:
            record("revenue", interval, total, ["Revenues", contract, *matches])
    return bridges


def _calculate(document, issuer, row, session, *, quarter):
    """Use only the latest unambiguous fiscal period, with no older-period fallback."""
    forms, length = ({"10-Q", "10-Q/A"}, (75, 105)) if quarter else (FORMS, (330, 380))
    fields = QUARTER if quarter else ANNUAL
    cutoff = session - timedelta(days=1)
    tags = dict(FLOW_TAGS)
    if not quarter:
        tags.update(operating_cash_flow=CASH_TAGS, capex=CAPEX_TAGS)
    series = {key: _period_rows(document, names, "USD", cutoff, forms, length)
              for key, names in tags.items()}
    periods = set().union(*(set(data) for data in series.values()))
    status, values = {}, {}
    result = dict(status=status, values=values, period_end=None)

    def exclude(reason):
        status.update({key: reason for key in fields})
        return result

    if not periods:
        return exclude("NO_PERIOD")
    end = max(p[1] for p in periods)
    result["period_end"] = end.isoformat()
    recent = [p for p in periods if p[1] == end]
    if len(recent) != 1 or any(p != recent[0] and p[1] >= recent[0][0] for p in periods):
        return exclude("AMBIGUOUS_PERIOD")
    period = recent[0]
    # A missing unit or bad amendment must not silently revive a prior USD fact.
    gaap = document["facts"]["us-gaap"]
    for names in tags.values():
        for name in names:
            for unit, entries in gaap.get(name, {}).get("units", {}).items():
                for raw in entries:
                    if raw.get("form") not in forms:
                        continue
                    filed = date.fromisoformat(raw["filed"])
                    if filed > cutoff or date.fromisoformat(raw["end"]) < end:
                        continue
                    if not raw.get("start") or raw["start"] > raw["end"] or raw["end"] > raw["filed"]:
                        return exclude("INVALID_PERIOD_OR_UNIT")
                    days = (date.fromisoformat(raw["end"]) - date.fromisoformat(raw["start"])).days
                    if length[0] <= days <= length[1] and unit != "USD":
                        return exclude("INVALID_PERIOD_OR_UNIT")
    facts = {key: data.get(period) for key, data in series.items()}
    latest = max(item["filed"] for item in facts.values() if item)
    current = [item for item in facts.values() if item and item["filed"] == latest]
    ids = {item["accession"] for item in current if item["status"] == "AVAILABLE"}
    if len(ids) != 1:
        return exclude("CONFLICT")
    accession = ids.pop()
    if not _verified(issuer, accession, latest, session, forms):
        return exclude("UNVERIFIED_FILING")
    for names in tags.values():
        for name in names:
            for fact in gaap.get(name, {}).get("units", {}).get("USD", []):
                if fact.get("accn") == accession and (
                        fact.get("form") != issuer["timeline"][accession]["form"]
                        or fact["filed"] != latest.isoformat()):
                    return exclude("UNVERIFIED_FILING")
    result.update(period_start=period[0].isoformat(), filed=latest.isoformat(), accession=accession)

    bridges = _reconcile_flows(gaap, series, period, accession,
                               issuer["timeline"][accession]["form"], latest)
    if bridges:
        result["reconciliations"] = bridges
        facts = {key: data.get(period) for key, data in series.items()}

    def compute(key, needs, calculation):
        for name in needs:
            item = facts[name]
            if not item:
                status[key] = "MISSING_FACT"
                return
            if item["status"] != "AVAILABLE":
                status[key] = "CONFLICT"
                return
            if (item["filed"], item["accession"]) != (latest, accession):
                status[key] = "OTHER_FILING"
                return
        value = calculation(*(facts[name]["value"] for name in needs))
        if isinstance(value, str):
            status[key] = value
        elif value is None or not isfinite(value):
            status[key] = "INVALID_DENOMINATOR"
        else:
            status[key] = "AVAILABLE"
            values[key] = value

    def ratio(a, b):
        return a / b if b > 0 else None

    compute("operating_margin", ("operating_income", "revenue"), ratio)
    compute("net_margin", ("net_income", "revenue"), ratio)
    if quarter:
        return result

    def fcf_margin(operating, capex, revenue):
        fcf = row.get("fcf")
        if (not fcf or any(x.startswith("FCF_") for x in row["blockers"])
                or not fcf["provenance_complete"] or fcf["accession"] != accession
                or (fcf["period_start"], fcf["period_end"]) != tuple(map(str, period))
                or fcf["operating_cash_flow_usd"] != operating or fcf["capex_usd"] != capex
                or capex < 0 or fcf["free_cash_flow_usd"] != operating - capex):
            return "UNRESOLVED_FCF"
        return ratio(operating - capex, revenue)

    def growth(revenue):
        prior = [item for p, item in series["revenue"].items() if p[1] == period[0]-timedelta(days=1)]
        if len(prior) != 1 or prior[0]["status"] != "AVAILABLE":
            return "NO_PRIOR_PERIOD"
        previous = prior[0]
        if (previous["filed"], previous["accession"]) != (latest, accession):
            return "OTHER_FILING"
        if any(b["metric"] == "revenue" for b in bridges) and (
                "Revenues" not in previous["tags"] or "Revenues" not in facts["revenue"]["tags"]):
            return "NO_PRIOR_PERIOD"
        return revenue/previous["value"] - 1 if previous["value"] > 0 and revenue > 0 else None

    def roe(net):
        # NetIncomeLoss belongs to the parent. Never substitute consolidated equity.
        equity = [_latest_equity(document, day, accession, latest, tags=("StockholdersEquity",))
                  for day in (period[0]-timedelta(days=1), end)]
        if any(x is None or x <= 0 for x in equity):
            return "UNRESOLVED_EQUITY"
        return net/(sum(equity)/2)

    def roic(operating):
        taxes = [_period_rows(document, (tag,), "USD", cutoff) for tag in TAX]
        value = _roic(document, period, accession, latest, operating, taxes)
        return value if value is not None else "UNRESOLVED_TAX_OR_CAPITAL"

    compute("cash_conversion", ("operating_cash_flow", "net_income"), ratio)
    compute("fcf_margin", ("operating_cash_flow", "capex", "revenue"), fcf_margin)
    compute("revenue_growth", ("revenue",), growth)
    compute("roe", ("net_income",), roe)
    compute("roic", ("operating_income",), roic)
    return result


def matrix(directory, issuer, row, session):
    from .debt_bounds import _document
    if row["cik"] != issuer["cik"] or row["companyfacts_sha256"] != issuer["facts"]["sha256"]:
        raise ValueError("matrix identity mismatch")
    document = _document(directory, issuer)
    return dict(paper_eligible=False, signal_generated=False,
                annual=_calculate(document, issuer, row, session, quarter=False),
                quarter=_calculate(document, issuer, row, session, quarter=True))
