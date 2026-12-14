"""Recheck immutable, reviewed SEC debt evidence for offline DCF sensitivity."""
import gzip
import json
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256

# Paired checksums of the independently archived comparison and SEC source index.
# New evidence requires a separate review. No automatic transfer to PAPER.
REVIEW_SHA = "f5f1c34fffc5fc9dca4c4a28f723263807b3754dd817200b167e2e3d62f52df2"
SOURCES_SHA = "4380b549c6408fa8a0a704373a1cd4951118e003ff983f705a30d91a77707af5"


def _verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("review digest mismatch")
    return json.loads(data)


def _net_debt(components):
    """Use only presentations present in the pinned review, never sum aggregates."""
    values = {tag: Decimal(value) for tag, value in components.items()}
    if not all(v.is_finite() and v >= 0 for v in values.values()):
        raise ValueError("invalid component")
    totals = []
    for tags in (
        ("DebtLongtermAndShorttermCombinedAmount",),
        ("DebtCurrent", "LongTermDebtNoncurrent"),
        ("ShortTermBorrowings", "LongTermDebt"),
        ("ShortTermBorrowings", "LongTermDebtCurrent", "LongTermDebtNoncurrent"),
        ("CommercialPaper", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"),
    ):
        if all(k in values for k in tags):
            totals.append(sum(values[k] for k in tags))
    if values.get("LongTermDebtCurrent") == 0 and "ShortTermBorrowings" not in values:
        totals.append(values["LongTermDebtNoncurrent"])
    if values.get("DebtCurrent") == 0:
        totals.append(values["LongTermDebt"])
    if len(totals) < 2 or len(set(totals)) != 1:
        raise ValueError("unreconciled debt")
    return totals[0] - values["CashAndCashEquivalentsAtCarryingValue"]


def load_reviews(directory):
    sources = _verified(directory / "sources.json", SOURCES_SHA)
    reviews = _verified(directory / "bridges.json", REVIEW_SHA)
    result = {}
    for symbol, row in reviews.items():
        review = row["review"]
        if review.get("net_debt_usd") is None:
            continue
        source = sources[symbol]
        filename = sha256(source["url"].encode()).hexdigest() + ".html.gz"
        statement = gzip.decompress((directory / "private" / filename).read_bytes())
        amount = _net_debt(review["gross_evidence"])
        if (source["cik"] != row["cik"] or source["accession"] != review["accession"]
                or source["report"] != review["end"] or sha256(statement).hexdigest() != source["sha"]
                or amount != Decimal(review["net_debt_usd"])):
            raise ValueError("unverified filing")
        result[symbol] = dict(row, source=source)
    return result


def reviewed_amount(review, issuer, result, session, acceptance_only):
    evidence, source = review["review"], review["source"]
    accepted = datetime.fromisoformat(source["accepted"]).astimezone(timezone.utc)
    observed = datetime.fromisoformat(evidence["local_available"]).astimezone(timezone.utc)
    filing = issuer["timeline"].get(evidence["accession"])
    if (not filing or filing["accepted"] != source["accepted"] or accepted.date() >= session
            or filing["day"] >= session.isoformat() or accepted > observed
            or (not acceptance_only and observed.date() >= session)
            or issuer["cik"] != review["cik"] or result["quote"]["instrument_id"] != review["identity"]
            or result["companyfacts_sha256"] != review["companyfacts"]
            or result["debt"].get("period_end") != evidence["end"]
            or result["fcf"]["accession"] != review["fcf_acc"]
            or result["shares"]["accessions"] != [review["shares_acc"]]
            or result["shares"]["value"] != review["shares"]
            or result["fcf"]["free_cash_flow_usd"] != review["fcf"]):
        return None
    return float(evidence["net_debt_usd"])
