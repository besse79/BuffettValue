"""Reconcile debt carrying values only on two externally pinned inline filings."""
from decimal import Decimal
import re
from xml.etree import ElementTree

INSTANCE = "{http://www.xbrl.org/2003/instance}"
AMOUNT = "{http://www.xbrl.org/2013/inlineXBRL}nonFraction"
NOTES = {"0000769397-26-000071": ("ADSK", "c-14"), "0001628280-26-072254": ("TTWO", "c-3")}
DISCOUNT = "DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet"
PRINCIPAL = "DebtInstrumentCarryingAmount"
COMBINED = "DebtLongtermAndShorttermCombinedAmount"
CASH = "CashAndCashEquivalentsAtCarryingValue"
SHORT = "ShortTermBorrowings"


def _require(condition):
    if not condition:
        raise ValueError("unreconciled debt note")


def _amounts(root, context, cik, end):
    units = [e for e in root.iter(INSTANCE+"unit") if e.get("id") == "usd"]
    contexts = [e for e in root.iter(INSTANCE+"context") if e.get("id") == context]
    _require(len(units) == len(contexts) == 1 and len(units[0]) == 1
             and units[0].findtext(INSTANCE+"measure") == "iso4217:USD")
    scope = contexts[0]
    _require(scope.findtext(INSTANCE+"entity/"+INSTANCE+"identifier") == f"{cik:010d}"
             and scope.findtext(INSTANCE+"period/"+INSTANCE+"instant") == end
             and scope.find(".//"+INSTANCE+"segment") is None
             and scope.find(".//"+INSTANCE+"scenario") is None)
    facts = {}
    for element in root.iter(AMOUNT):
        if element.get("contextRef") == context:
            identifier = element.get("id")
            _require(identifier and identifier not in facts)
            facts[identifier] = element
    refs = {}

    def read(index, concept):
        key = f"f-{index}"
        _require(key in facts)
        item = facts[key]
        text = item.text or ""
        name = concept if ":" in concept else "us-gaap:" + concept
        _require(item.get("name") == name and item.get("unitRef") == "usd"
                 and item.get("scale") == "6" and item.get("sign") is None
                 and not len(item) and re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]+)?", text))
        refs[key] = name
        return Decimal(text.replace(",", "")) * 1_000_000

    return read, refs


def reconcile(symbol, source, review, statement):
    """Caller must verify statement, comparison and source-manifest hashes first."""
    accession = review["accession"]
    expected, context = NOTES[accession]
    _require(symbol == expected and source["accession"] == accession
             and source["report"] == review["end"] and review["net_debt_usd"] is None)
    read, refs = _amounts(ElementTree.fromstring(statement), context, source["cik"], review["end"])
    original = {key: Decimal(value) for key, value in review["gross_evidence"].items()}
    if symbol == "ADSK":
        # The 10-Q reports commercial paper separately from both note maturities.
        cash, short = read(166, CASH), read(200, SHORT)
        notes = read(864, "LongTermDebt")
        _require(notes == read(202, "NotesPayableCurrent") + read(218, "LongTermNotesPayable")
                 and notes == read(862, PRINCIPAL) - read(863, DISCOUNT))
        _require(original == {CASH: cash, SHORT: short, "LongTermDebt": notes})
        carrying = short + notes
    else:
        # The combined amount is face value. Discounts and issue costs have
        # already reduced both balance sheet carrying amounts.
        cash, short = read(30, CASH), read(74, SHORT)
        long = read(78, "LongTermDebtNoncurrent")
        face = read(783, COMBINED)
        short_face = read(730, "ttwo:ShortTermDebtGross")
        short_cost = read(732, "ttwo:ShortTermDebtUnamortizedDiscountPremiumAndDebtIssuanceCostsNet")
        long_face, long_cost = read(700, PRINCIPAL), read(702, DISCOUNT)
        _require(short == read(733, SHORT) == short_face-short_cost
                 and long == read(703, "LongTermDebtNoncurrent") == long_face-long_cost
                 and short_face + long_face == face)
        _require(original == {CASH: cash, SHORT: short, "LongTermDebtNoncurrent": long, COMBINED: face})
        carrying = short + long
    return dict(review, original_reason=review["reason"], reason="RECONCILED_CARRYING_VALUE",
                carrying_usd=str(carrying), net_debt_usd=str(carrying-cash),
                note_context=context, note_facts=refs)
