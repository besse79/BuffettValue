"""Reconcile reported cash only. Never infer debt, excess capital or a DCF."""
from decimal import Decimal
import gzip
from hashlib import sha256

from .coverage import instant
from .debt_batch import Batch, COMBINED_CASH, _document, _require, _values

RESTRICTED = "RestrictedCashAndCashEquivalents"
BANK = "CashAndDueFromBanks"
DEPOSITS = "InterestBearingDepositsInBanks"
INVESTMENTS = "ShortTermInvestments"
AVAILABLE = "CashCashEquivalentsAndFederalFundsSold"
# CIK, accession, restricted cash in USD millions, signed-off presentation.
FILINGS = {
    "AXP": (4962, "0000004962-26-000409", 166, INVESTMENTS),
    "COF": (927628, "0000927628-26-000152", 442, AVAILABLE),
}


def split(symbol, amounts):
    _, _, restricted, extra = FILINGS[symbol]
    _require(set(amounts) == {BANK, DEPOSITS, RESTRICTED, COMBINED_CASH, extra}
             and all(v.is_finite() and v >= 0 for v in amounts.values()), "INCOMPLETE_CASH")
    _require(amounts[RESTRICTED] == Decimal(restricted) * 1000000, "RESTRICTED_MISMATCH")
    residual = amounts[COMBINED_CASH] - amounts[RESTRICTED]
    subtotal = amounts[BANK] + amounts[DEPOSITS]
    if symbol == "AXP":
        # The line including restricted investments is a component of the total.
        # Do not deduct the Lending Trust component a second time.
        _require(subtotal + amounts[INVESTMENTS] == amounts[COMBINED_CASH], "TOTAL_MISMATCH")
    else:
        _require(subtotal == amounts[AVAILABLE] == residual, "TOTAL_MISMATCH")
    _require(residual >= 0, "RESTRICTED_EXCEEDS_BALANCE")
    return residual


def availability(accepted, receipts, as_of):
    times = [instant(t) for t in receipts]
    _require(instant(accepted) <= min(times) and max(times) <= instant(as_of),
             "NOT_OBSERVED_AS_OF")
    return max(times).isoformat()


def reconcile(directory, facts, issuer, as_of):
    symbol, = issuer["symbols"]
    cik, acc, _, extra = FILINGS[symbol]
    source = Batch(directory, facts).sources[symbol]
    filing = issuer["timeline"][acc]
    end = source["report"]
    _require(cik == issuer["cik"] == source["cik"] and source["accession"] == acc
             and end == "2026-09-30" and source["accepted"] == filing["accepted"]
             and end < filing["day"] and filing["form"] == "10-Q", "IDENTITY_OR_PERIOD")
    local = availability(source["accepted"], [source["observed"], issuer["observed"],
                                              issuer["facts"]["observed_at"]], as_of)
    path = directory / "private" / (sha256(source["url"].encode()).hexdigest() + ".html.gz")
    with gzip.open(path, "rb") as stream:
        raw = stream.read(24000001)
    _require(len(raw) <= 24000000 and sha256(raw).hexdigest() == source["sha"], "STATEMENT_DIGEST")
    tags = {COMBINED_CASH, RESTRICTED, BANK, DEPOSITS, extra}
    values, context, refs = _values(raw, source, tags)
    residual = split(symbol, values)
    doc = _document(facts, issuer)["facts"]["us-gaap"]
    for tag in tags:
        matches = [(unit, item) for unit, rows in doc[tag]["units"].items() for item in rows
                   if item["accn"] == acc and item["end"] == end]
        _require(matches and all(unit == "USD" and "start" not in item
                                 and item["filed"] == filing["day"] and item["form"] == "10-Q"
                                 and type(item["val"]) in (int, float)
                                 and Decimal(str(item["val"])) == values[tag]
                                 for unit, item in matches), "COMPANY_FACTS_MISMATCH")
    return dict(symbol=symbol, source=source, context=context, refs=refs,
                companyfacts_sha256=issuer["facts"]["sha256"], local_available=local,
                as_of=instant(as_of).isoformat(), amounts_usd={k: str(v) for k, v in values.items()},
                excluding_restricted_usd=str(residual), paper_eligible=False, dcf_eligible=False)
