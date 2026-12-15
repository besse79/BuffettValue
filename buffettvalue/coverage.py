"""Offline issuer coverage. Independent from the daily scanner and PAPER ledger."""
import argparse
import gzip
import json
import re
from math import isfinite
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from .debt_review import load_reviews, reviewed_amount
from .fundamentals import fundamental_quality
from .sec import net_debt, summarize
from .valuation import dcf

# Symmetric stress around the approved central assumptions. Research only.
SCENARIOS = {"pessimistic": (0.01, 0.11, 0.01), "central": (0.03, 0.10, 0.02),
             "optimistic": (0.05, 0.09, 0.03)}
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("timezone required")
    return stamp.astimezone(timezone.utc)


def filing_view(issuer, session):
    """Reconstruct date-bounded Company Facts, retaining concurrent revisions."""
    observed = instant(issuer["observed"])
    if (str(issuer["cik"]) != str(issuer["facts"]["cik"])
            or observed < instant(issuer["facts"]["observed_at"])):
        raise ValueError("issuer or receipt mismatch")
    facts = {"us-gaap": {}, "dei": {}}
    for tax, tag, unit, start, end, accepted, accession, values, flags in issuer["rows"]:
        filing = issuer["timeline"][accession]
        receipt = instant(accepted)
        day = date.fromisoformat(filing["day"])
        if (not ACCESSION.fullmatch(accession) or receipt != instant(filing["accepted"])
                or receipt > observed or date.fromisoformat(end) > day
                or (start and date.fromisoformat(start) > date.fromisoformat(end))
                or not values):
            raise ValueError("inconsistent filing")
        if max(day, receipt.date()) >= session:
            continue
        rows = facts[tax].setdefault(tag, {"units": {}})["units"].setdefault(unit, [])
        for value in values:
            row = dict(accn=accession, form=filing["form"], filed=filing["day"], end=end, val=value)
            if start:
                row["start"] = start
            rows.append(row)
    return {"cik": issuer["cik"], "facts": facts}


def sensitivity(fcf, debt, shares, close):
    result = {}
    for name, (growth, discount, terminal) in SCENARIOS.items():
        value = dcf(fcf, growth, discount, terminal, 10, debt, shares, close)
        result[name] = {key: value[key] for key in
                        ("intrinsic_per_share", "margin_of_safety", "terminal_share_of_enterprise_value")}
    return result


def assess(issuer, quote, session, *, acceptance_only=False, reviews=None):
    """Strict by default. Local receipt after session never qualifies for PIT."""
    result = dict(cik=issuer["cik"], symbols=issuer["symbols"], paper_eligible=False,
                  companyfacts_sha256=issuer["facts"]["sha256"], observed=issuer["observed"],
                  blockers=[], scenarios={})
    blocked = result["blockers"]
    if quote is None:
        blocked.append("NO_VERIFIED_QUOTE")
    elif (quote["cik"] != issuer["cik"] or [quote["symbol"]] != issuer["symbols"]
          or quote["currency"] != "USD" or quote["mic"] not in ("XNAS", "XNYS", "BATS")
          or quote["date"] != session.isoformat() or not UUID(quote["instrument_id"]).int
          or type(quote["close"]) not in (int, float) or not isfinite(quote["close"])
          or quote["close"] <= 0 or quote["split_quarantine"] is not False):
        blocked.append("IDENTITY_CURRENCY_OR_SPLIT")
    else:
        result.update(quote=quote)
        if not acceptance_only:
            observed = instant(quote["observed"])
            if (not quote.get("close_time") or observed.date() != session
                    or instant(quote["close_time"]).date() != session
                    or instant(quote["close_time"]) > observed):
                blocked.append("QUOTE_NOT_OBSERVED")
            if (not quote.get("identity_valid_from")
                    or date.fromisoformat(quote["identity_valid_from"]) > session
                    or (quote.get("identity_valid_to")
                        and date.fromisoformat(quote["identity_valid_to"]) <= session)):
                blocked.append("IDENTITY_NOT_DATED")
    if not acceptance_only and instant(issuer["observed"]).date() >= session:
        blocked.append("SEC_NOT_OBSERVED")
        return result
    document = filing_view(issuer, session)
    cutoff = session - timedelta(days=1)
    quality = fundamental_quality(document, cutoff)
    facts = summarize(document, cutoff)
    debt = net_debt(document, cutoff)
    shares = facts["shares"]
    fcf = facts["annual_fcf"][-1] if facts["annual_fcf"] else None
    result.update(quality=quality["fcf_resilience"].get("score"), latest=quality["latest"],
                  quarter=quality["quarterly"], debt=debt, shares=shares, fcf=fcf)
    for name, status, item, end, limit in (
        ("FCF", facts["latest_fcf_status"], fcf, "period_end", 550),
        ("SHARES", facts["shares_status"], shares, "end", 550),
        ("DEBT", debt.get("reason", debt["status"]), debt, "period_end", 180),
    ):
        if status != "AVAILABLE":
            blocked.append(status if status.startswith(name + "_") else name + "_" + status)
        elif not item.get("provenance_complete", True) or not (
            item.get("accession") or len(item.get("accessions", [])) == 1
        ):
            blocked.append(name + "_PROVENANCE")
        elif not 0 <= (session - date.fromisoformat(item[end])).days <= limit:
            blocked.append(name + "_STALE")
    if reviews and blocked in (["DEBT_UNRESOLVED"], ["DEBT_UNMODELED_DEBT_COMPONENT"]):
        review = reviews.get(quote["symbol"])
        if review:
            amount = reviewed_amount(review, issuer, result, session, acceptance_only)
            if amount is not None and 0 <= (session - date.fromisoformat(debt["period_end"])).days <= 180:
                result["debt_review"] = dict(source=review["source"], evidence=review["review"])
                result["scenarios"] = sensitivity(fcf["free_cash_flow_usd"], amount,
                                                  shares["value"], quote["close"])
    if not blocked:
        result["scenarios"] = sensitivity(fcf["free_cash_flow_usd"], debt["value_usd"],
                                          shares["value"], quote["close"])
    return result


def report(index, quotes, session, acceptance_only=False, reviews=None, debt_facts=None, matrix_facts=None,
           debt_batch=None):
    batch = None
    if debt_batch is not None:
        if not acceptance_only or debt_facts is None:
            raise ValueError("debt batch requires exploratory mode with original facts")
        from .debt_batch import Batch
        batch = Batch(debt_batch, debt_facts)
    metadata = json.loads(index.read_bytes())
    rows, counts = [], Counter()
    for cik, (key, digest) in metadata["chunks"].items():
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("invalid archive key")
        raw = gzip.decompress((index.parent / "private" / (key + ".gz")).read_bytes())
        if sha256(raw).hexdigest() != digest:
            raise ValueError("archive integrity")
        issuer = json.loads(raw)
        if str(issuer["cik"]) != cik:
            raise ValueError("index identity mismatch")
        row = assess(issuer, quotes.get(cik), session, acceptance_only=acceptance_only, reviews=reviews)
        if batch is not None:
            outcome = batch.apply(issuer, row, session)
            if outcome:
                row["debt_batch"] = dict(status=outcome, paper_eligible=False)
                counts["BATCH_" + outcome] += 1
        if debt_facts is not None:
            from .debt_bounds import diagnose
            review = diagnose(debt_facts, issuer, row, session, acceptance_only=acceptance_only)
            if review:
                row["debt_diagnostic"] = review
                counts["DIAGNOSTIC_" + review.get("reason", review["status"])] += 1
        if matrix_facts is not None:
            if not acceptance_only:
                raise ValueError("matrix requires explicit exploratory mode")
            from .research_matrix import matrix
            row["matrix"] = matrix(matrix_facts, issuer, row, session)
        rows.append(row)
        counts.update(row["blockers"] or ["VALUED"])
        if "debt_review" in row:
            counts["VALUED_WITH_REVIEW"] += 1
    return dict(schema=1, session=session.isoformat(), scenarios=SCENARIOS, years=10,
                policy="ACCEPTANCE_ONLY" if acceptance_only else "LOCAL_RECEIPT_REQUIRED",
                signal_generated=False, paper_eligible=False, counts=counts, issuers=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("quotes", type=Path)
    parser.add_argument("session", type=date.fromisoformat)
    parser.add_argument("--acceptance-only", action="store_true")
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--debt-facts", type=Path)
    parser.add_argument("--matrix-facts", type=Path)
    parser.add_argument("--statement-notes", action="store_true")
    parser.add_argument("--debt-batch", type=Path)
    args = parser.parse_args()
    if args.statement_notes and not (args.reviews and args.acceptance_only):
        parser.error("--statement-notes requires --reviews and --acceptance-only")
    reviews = load_reviews(args.reviews, statement_notes=args.statement_notes) if args.reviews else None
    print(json.dumps(report(args.index, json.loads(args.quotes.read_bytes()), args.session,
                            args.acceptance_only, reviews,
                            args.debt_facts, args.matrix_facts, args.debt_batch),
                     allow_nan=False, sort_keys=True))
