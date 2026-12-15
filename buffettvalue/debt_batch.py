"""Research-only debt reviews from pinned SEC statements and paired Company Facts."""
from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha256
import json
import re
from xml.etree import ElementTree

from .debt_bounds import CASH, CURRENT, NONCURRENT, TOTAL, GROSS, _document
from .statement_notes import AMOUNT, INSTANCE, PRINCIPAL, DISCOUNT

MANIFEST = "236b9f0de9563cdd0abcbf9a4afe341cde678f0ee3db2dd8ae4f53f48e52ee3b"
# Only these statements have had their note and balance sheet scope compared.
# The symbols here are also bound to the exact accession, CIK and digest in MANIFEST.
POLICIES = {
    "COR": "current", "DELL": "current", "VLTO": "current",
    "BRO": "maturities", "CHRW": "maturities", "KEYS": "maturities",
    "MCO": "maturities", "INTU": "maturities", "AMGN": "maturities",
    "PTC": "ptc", "RCL": "rcl", "TEL": "tel", "BMY": "bmy",
}
CURRENT_TOTAL = "DebtCurrent"
ISSUE_COSTS = "UnamortizedDebtIssuanceExpense"
INCLUSIVE = "LongTermDebtAndCapitalLeaseObligations"
SHORT = "ShortTermBorrowings"
BANK = "ShortTermBankLoansAndNotesPayable"
STANDARD = {CASH, CURRENT, NONCURRENT, TOTAL, GROSS, CURRENT_TOTAL, INCLUSIVE, INCLUSIVE+"Current",
            SHORT, BANK, "ShortTermDebtCurrent", "CommercialPaper", "FinanceLeaseLiability",
            "FinanceLeaseLiabilityCurrent", "FinanceLeaseLiabilityNoncurrent"}
CUSTOM = {"ptc:GrossDebt", "rcl:DebtLongTermAndShortTermIncludingFinancingCosts",
          "tel:CurrentAndLongTermDebt", "tel:DebtInstrumentCarryingAmount1"}


def _require(test, reason):
    if not test:
        raise ValueError(reason)


def _values(statement, source, tags):
    _require(b"<!DOCTYPE" not in statement.upper(), "UNSAFE_DOCUMENT")
    root = ElementTree.fromstring(statement)
    contexts = [e for e in root.iter(INSTANCE+"context")
                if e.findtext(INSTANCE+"period/"+INSTANCE+"instant") == source["report"]
                and e.findtext(INSTANCE+"entity/"+INSTANCE+"identifier") == f'{source["cik"]:010d}'
                and e.find(".//"+INSTANCE+"segment") is None
                and e.find(".//"+INSTANCE+"scenario") is None]
    _require(len(contexts) == 1 and contexts[0].get("id"), "CONTEXT_MISMATCH")
    context = contexts[0].get("id")
    units = {e.get("id") for e in root.iter(INSTANCE+"unit")
             if e.get("id") and len(e) == 1 and e.findtext(INSTANCE+"measure") == "iso4217:USD"}
    amounts, refs = {}, {}
    for fact in root.iter(AMOUNT):
        tag = fact.get("name", "")
        if tag.startswith("us-gaap:"):
            tag = tag.split(":")[1]
        elif tag not in CUSTOM:
            continue
        if tag not in tags or fact.get("contextRef") != context:
            continue
        number = "".join(fact.itertext()).strip()
        _require(fact.get("unitRef") in units and fact.get("scale", "0") in ("0", "3", "6", "9")
                 and fact.get("id") and fact.get("sign") is None
                 and fact.get("format", "").split(":")[-1] in ("", "num-dot-decimal", "numdotdecimal")
                 and re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", number),
                 "INVALID_AMOUNT_OR_UNIT")
        value = Decimal(number.replace(",", "")) * 10**int(fact.get("scale", "0"))
        _require(amounts.setdefault(tag, value) == value, "AMBIGUOUS_AMOUNT")
        refs.setdefault(tag, []).append(fact.get("id"))
    return amounts, context, refs


def _reconcile(symbol, values):
    policy = POLICIES[symbol]
    required = {CASH}
    checked = set()

    def amount(tag):
        _require(tag in values and values[tag].is_finite() and values[tag] >= 0, "MISSING_OR_INVALID_AMOUNT")
        required.add(tag)
        return values[tag]

    def match(a, b, label):
        _require(a == b, label)
        checked.add(label)

    if policy in ("current", "maturities"):
        # In these filings the reviewed debt table reports total carrying value.
        gross = amount(TOTAL)
        match(gross, amount(CURRENT_TOTAL if policy == "current" else CURRENT) + amount(NONCURRENT),
              "CARRYING_SPLIT")
        if symbol in ("DELL", "INTU"):
            match(gross, amount(PRINCIPAL)-amount(DISCOUNT), "NET_OF_ISSUE_COSTS")
    elif policy == "bmy":
        # The short-term balance already includes current maturities.
        match(amount(SHORT), amount(CURRENT_TOTAL), "DUPLICATED_SUBTOTAL")
        match(amount(SHORT), amount(BANK)+amount(CURRENT), "CURRENT_SPLIT")
        match(amount(TOTAL), amount(CURRENT)+amount(NONCURRENT), "LONG_TERM_SPLIT")
        gross = amount(SHORT)+amount(NONCURRENT)
        match(gross, amount(BANK)+amount(TOTAL), "CARRYING_SPLIT")
    elif policy == "tel":
        gross = amount("tel:CurrentAndLongTermDebt")
        match(gross, amount(CURRENT_TOTAL)+amount(NONCURRENT), "CARRYING_SPLIT")
        match(gross, amount("tel:DebtInstrumentCarryingAmount1")-amount(DISCOUNT), "NET_OF_ISSUE_COSTS")
    elif policy == "ptc":
        gross = amount(GROSS)
        match(gross, amount(CURRENT)+amount(TOTAL), "CARRYING_SPLIT")
        match(gross, amount("ptc:GrossDebt")-amount(ISSUE_COSTS), "NET_OF_ISSUE_COSTS")
    elif policy == "rcl":
        gross = amount(GROSS)
        match(amount(CURRENT_TOTAL), amount(INCLUSIVE+"Current"), "DUPLICATED_SUBTOTAL")
        match(gross, amount(CURRENT_TOTAL)+amount(INCLUSIVE), "CARRYING_SPLIT")
        match(gross, amount("rcl:DebtLongTermAndShortTermIncludingFinancingCosts")-amount(ISSUE_COSTS),
              "NET_OF_ISSUE_COSTS")
    else:
        raise ValueError("UNREVIEWED_PRESENTATION")
    _require(required == set(values), "UNEXPLAINED_COMPONENT")
    return gross, gross-amount(CASH), sorted(checked)


def _review(directory, facts, issuer, row, session, source):
    from .coverage import instant, ACCESSION
    symbol = row["symbols"][0]
    acc = source["accession"]
    filing = issuer["timeline"].get(acc)
    end = source["report"]
    accepted = instant(source["accepted"])
    _require(issuer["symbols"] == [symbol] == row["symbols"] and issuer["cik"] == source["cik"]
             == row["cik"] == row["quote"]["cik"] and row["quote"]["symbol"] == symbol
             and row["companyfacts_sha256"] == issuer["facts"]["sha256"]
             and ACCESSION.fullmatch(acc) and filing and filing["accepted"] == source["accepted"]
             and filing["form"] in ("10-K", "10-Q", "10-K/A", "10-Q/A")
             and end == row["debt"]["period_end"] and end <= filing["day"] < session.isoformat()
             and accepted.date() < session and accepted <= instant(source["observed"])
             and accepted <= instant(issuer["facts"]["observed_at"])
             and 0 <= (session-date.fromisoformat(end)).days <= 180, "IDENTITY_OR_TIME_MISMATCH")
    url = source["url"]
    prefix = f'https://www.sec.gov/Archives/edgar/data/{source["cik"]}/{acc.replace("-", "")}/'
    _require(url.startswith(prefix) and re.fullmatch(r"[a-zA-Z0-9._-]+\.htm", url[len(prefix):]),
             "SOURCE_MISMATCH")
    path = directory/"private"/(sha256(url.encode()).hexdigest()+".html.gz")
    with gzip.open(path, "rb") as stream:
        raw = stream.read(24_000_001)
    _require(len(raw) <= 24_000_000 and sha256(raw).hexdigest() == source["sha"], "STATEMENT_DIGEST")
    tags = STANDARD | CUSTOM
    if symbol in ("RCL", "PTC"):
        tags.add(ISSUE_COSTS)
    if symbol in ("DELL", "INTU", "TEL"):
        tags.add(DISCOUNT)
    if symbol in ("DELL", "INTU"):
        tags.add(PRINCIPAL)
    values, context, refs = _values(raw, source, tags)
    facts_doc = _document(facts, issuer)
    matched = {}
    for tag in tags-CUSTOM:
        units = facts_doc["facts"]["us-gaap"].get(tag, {}).get("units", {})
        for unit, entries in units.items():
            for record in entries:
                if record.get("accn") != acc or record.get("end") != end:
                    continue
                _require(unit == "USD" and "start" not in record and record["filed"] == filing["day"]
                         and record["form"] == filing["form"] and type(record["val"]) in (float, int),
                         "FACT_SCOPE_MISMATCH")
                value = Decimal(str(record["val"]))
                _require(matched.setdefault(tag, value) == value, "CONFLICTING_FILING_FACTS")
    _require(matched == {k: v for k, v in values.items() if k not in CUSTOM}, "STATEMENT_FACT_MISMATCH")
    gross, net, checks = _reconcile(symbol, values)
    return dict(accession=acc, end=end, local_available=max(instant(source["observed"]),
                instant(issuer["observed"])).isoformat(), net_debt_usd=str(net), carrying_usd=str(gross),
                gross_evidence={k: str(v) for k, v in values.items()}, context=context, refs=refs,
                checks=checks, reason="REVIEWED_BALANCE_AND_NOTE", paper_eligible=False)


class Batch:
    def __init__(self, directory, facts):
        self.directory, self.facts = directory, facts
        data = (directory/"sources.json").read_bytes()
        _require(sha256(data).hexdigest() == MANIFEST, "BATCH_MANIFEST_DIGEST")
        self.sources = json.loads(data)

    def apply(self, issuer, row, session):
        from .coverage import sensitivity
        if row["scenarios"] or len(row["blockers"]) != 1 or not row["blockers"][0].startswith("DEBT_"):
            return
        symbol = row["symbols"][0]
        source = self.sources.get(symbol)
        if not source or symbol not in POLICIES:
            return "NO_PRIMARY_REVIEW" if not source else "UNRECONCILED_PRESENTATION"
        _require(row["blockers"][0] in ("DEBT_UNRESOLVED", "DEBT_UNMODELED_DEBT_COMPONENT"),
                 "UNSUPPORTED_BLOCKER")
        evidence = _review(self.directory, self.facts, issuer, row, session, source)
        row["debt_review"] = dict(source=source, evidence=evidence)
        row["scenarios"] = sensitivity(row["fcf"]["free_cash_flow_usd"], float(evidence["net_debt_usd"]),
                                       row["shares"]["value"], row["quote"]["close"])
        return "RECONCILED"
