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


# Second review includes five reconciliations of balance-sheet and debt-note totals.
UPDATED_SOURCES_SHA = "0b0cb649c7f81b39e1ce50792ff79b8fd7f8f168842ead93e327b5f0ebe4cc8d"
UPDATED_REVIEW_SHA = "0f4021f390a5d1310ff6d492480b8f611d21b3024f371b61462918412ec9cb3a"
PRESENTATIONS = {
    "0001571949-26-000015": "ICE",
    "0001628280-26-069615": "LITE",
    "0000864749-26-000121": "TRMB",
    "0001437749-26-035083": "VRSK",
    "0001628280-26-078440": "COO",
}


def _statement_debt(accession, values):
    """Match the exact audited subtotals. Applicable only inside pinned source pairs."""
    symbol = PRESENTATIONS[accession]
    gross = values["DebtLongtermAndShorttermCombinedAmount"]
    cash = values["CashAndCashEquivalentsAtCarryingValue"]
    if symbol in ("ICE", "LITE", "TRMB"):
        short = values["ShortTermBorrowings"]
        long = values["LongTermDebtNoncurrent"]
        # ICE and LITE tag the same short-term subtotal twice. TRMB discloses
        # total debt less short-term borrowings = non-current balance.
        if symbol in ("ICE", "LITE") and values["LongTermDebtCurrent"] != short:
            raise ValueError("short-term debt presentation mismatch")
    else:
        short = values["DebtCurrent"]
        long = values["LongTermDebtAndCapitalLeaseObligations"]
        current_lease = values["FinanceLeaseLiabilityCurrent"]
        noncurrent_lease = values["FinanceLeaseLiabilityNoncurrent"]
        # COO tags each subtotal excluding financing leases separately.
        if symbol == "COO":
            loan = values["ShortTermBorrowings"]
            notes = values["LongTermDebtNoncurrent"]
        else:
            # VRSK note 7, September 30 column, USD in tenths of millions.
            # Eight senior notes net of revolving facility issuance costs.
            loan = Decimal(2495) * 100000
            notes = Decimal(sum((6037, 4962, 4938, 5884, 6933, 4951, 3466, 4914, -15))) * 100000
        if short != loan + current_lease or long != notes + noncurrent_lease:
            raise ValueError("lease presentation mismatch")
    if short + long != gross:
        raise ValueError("debt note mismatch")
    return gross - cash


def _verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("review digest mismatch")
    return json.loads(data)


def _net_debt(components, accession=None):
    """Use only presentations present in the pinned review, never sum aggregates."""
    values = {tag: Decimal(value) for tag, value in components.items()}
    if not all(v.is_finite() and v >= 0 for v in values.values()):
        raise ValueError("invalid component")
    if accession in PRESENTATIONS:
        return _statement_debt(accession, values)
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


def load_reviews(directory, *, statement_notes=False):
    from .statement_notes import NOTES, reconcile
    manifest = directory / "sources.json"
    updated = sha256(manifest.read_bytes()).hexdigest() == UPDATED_SOURCES_SHA
    sources = _verified(manifest, UPDATED_SOURCES_SHA if updated else SOURCES_SHA)
    reviews = _verified(directory / "bridges.json", UPDATED_REVIEW_SHA if updated else REVIEW_SHA)
    result = {}
    for symbol, row in reviews.items():
        review = row["review"]
        note = statement_notes and updated and review.get("accession") in NOTES
        if not note and review.get("net_debt_usd") is None:
            continue
        source = sources[symbol]
        filename = sha256(source["url"].encode()).hexdigest() + ".html.gz"
        statement = gzip.decompress((directory / "private" / filename).read_bytes())
        accession = review["accession"]
        if PRESENTATIONS.get(accession, symbol) != symbol:
            raise ValueError("reviewed symbol mismatch")
        if (source["cik"] != row["cik"] or source["accession"] != review["accession"]
                or source["report"] != review["end"] or sha256(statement).hexdigest() != source["sha"]):
            raise ValueError("unverified filing")
        if note:
            review = reconcile(symbol, source, review, statement)
        elif _net_debt(review["gross_evidence"], accession) != Decimal(review["net_debt_usd"]):
            raise ValueError("unverified amount")
        result[symbol] = dict(row, source=source, review=review)
    return result


def reviewed_amount(review, issuer, result, session, acceptance_only):
    evidence, source = review["review"], review["source"]
    if evidence.get("note_context") and not acceptance_only:
        return None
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
