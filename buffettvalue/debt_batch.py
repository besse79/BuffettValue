"""Research-only debt reviews from pinned SEC statements and paired Company Facts."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import gzip
from hashlib import sha256
import json
import re
from xml.etree import ElementTree

from .debt_bounds import CASH, CURRENT, NONCURRENT, TOTAL, GROSS, _document
from .statement_notes import AMOUNT, INSTANCE, PRINCIPAL, DISCOUNT

EXTENDED_MANIFEST = "2f03f075986be99a7db300319d15407c730785ce1bfdefe6d96012ea0706cba5"
MANIFEST = "236b9f0de9563cdd0abcbf9a4afe341cde678f0ee3db2dd8ae4f53f48e52ee3b"
# Only these statements have had their note and balance sheet scope compared.
# The symbols here are also bound to the exact accession, CIK and digest in MANIFEST.
POLICIES = {
    "WSM": "wsm",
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


# These rules describe specific reviewed statements, never a ticker across time.
# An equation equates the sum of the left tags to the sum of the right tags.
# Amounts used in checks do not enter the carrying amount a second time.
FULL = INCLUSIVE + "IncludingCurrentMaturities"
ALL = "DebtAndCapitalLeaseObligations"
DUE = INCLUSIVE + "Current"
LEASE = "FinanceLeaseLiability"
LC, LN = LEASE+"Current", LEASE+"Noncurrent"
CP = "CommercialPaper"
COST = "DeferredFinanceCostsNet"
UNAMORTIZED = "DebtInstrumentUnamortizedDiscountPremiumNet"
OFFSET = "DebtInstrumentUnamortizedDiscount"
# Bound to each filing through the immutable batch digest and accession.
# Each bridge checks (sum of tagged amounts) - (sum of tagged amounts)
# against the adjustments in the notes, expressed in thousands of USD.
SWAP = "HedgedLiabilityFairValueHedgeCumulativeIncreaseDecrease"
PREMIUM = "msft:PremiumOnDebtExchange1"
NEGATIVE_TAGS = {"AVGO": {DISCOUNT}, "ZTS": {UNAMORTIZED, SWAP}}
COMBINED_CASH = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
RESTRICTED = "RestrictedCash"
EQUIVALENTS = "CashEquivalentsAtCarryingValue"
RESTRICTED_CURRENT = "RestrictedCashCurrent"
CASH_INCLUDING_DISCONTINUED = "CashAndCashEquivalentsAtCarryingValueIncludingDiscontinuedOperations"
FACE = "DebtInstrumentFaceAmount"

# Exact dated disclosures within the pinned filing. A program limit does
# not prove how much was drawn. An absent XBRL balance does not prove zero.
NO_PAPER_NOTES = {
    "WSM": "third quarter of fiscal 2026 with no outstanding borrowings under our revolving line of credit",
    "NXPI": ("We have a $ 2 billion Commercial Paper Program to support general corporate purposes. "
             "As of September 27, 2026, we had no commercial paper notes outstanding"),
    "CTAS": ("As of August 31, 2026 and May 31, 2026, there was no commercial paper outstanding "
             "and no borrowings on our revolving credit facility."),
    "NOC": "At September 30, 2026, there were no commercial paper borrowings outstanding.",
}
GD_NET = "gd:DebtLongTermAndShortTermCombinedAmountNet"
GD_LONG = "gd:DebtLongTermAndShortTermCombinedAmountExcludingCurrentMaturities"
GD_COST = "DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet"
NEGATIVE_TAGS["IEX"] = {GD_COST}
NOTE_BRIDGES = {
    "IEX": ("0000832101-26-000029", (
        ("FACE", (TOTAL,), (), (1759000,)),
        ("CURRENT", (CURRENT,), (), (400,)),
        ("DISCOUNT", (GD_COST,), (), (-7500,)),
        ("OTHER", ("OtherBorrowings",), (), (500,)),
    )),
    "GD": ("0000040533-26-000038", (
        ("FACE", (GROSS,), (), (7070000,)),
        ("CURRENT", (CURRENT_TOTAL,), (), (756000,)),
        ("COSTS", (GD_COST,), (), (54000,)),
    )),
    "IBM": ("0000051143-26-000095", (
        ("TOTAL_DEBT", (SHORT, NONCURRENT), (), (63817000,)),
        ("MATURITIES_WITHIN_SHORT", (SHORT,), (DUE,), (4000,)),
        ("BEFORE_MATURITIES", (DUE, INCLUSIVE), (), (63813000,)),
    )),
    "CINF": ("0000020286-26-000060", (
        ("DEBT_EXCLUDING_LEASES", ("NotesPayable", TOTAL), (), (808000,)),
        ("LEASE_DIFFERENCE", (INCLUSIVE,), (TOTAL,), (67000,)),
        ("NOTES_PAYABLE", ("NotesPayable",), (), (17000,)),
    )),
    "NXPI": ("0001413447-26-000059", (
        ("UNDRAWN_PROGRAM_CAPACITY", (CP,), (), (2000000,)),
        ("PRINCIPAL", (FACE,), (), (11039000,)),
    )),
    "NOC": ("0001133421-26-000038", (
        ("CURRENT_MATURITIES", (CURRENT,), (), (764000,)),
        ("NET_OF_CURRENT", (NONCURRENT,), (), (14433000,)),
    )),
    "CTAS": ("0000723254-26-000047", (
        ("MATURING_SENIOR_NOTE", (CURRENT,), (), (1000000, -709)),
        ("LATER_SENIOR_NOTES", (NONCURRENT,), (), (400000, 800000, 236550, -6996)),
    )),
    "ROL": ("0000084839-26-000045", (
        ("SHORT_BORROWINGS", (SHORT,), (), (239562,)),
        ("ISSUANCE_AND_DISCOUNT", (COST, OFFSET), (), (5871, 6542)),
    )),
    "MDLZ": ("0001628280-26-068256", (
        ("COMMERCIAL_PAPER_AND_BANK_LOANS", (SHORT,), (), (3610000, 43000)),
        ("NONCURRENT", (INCLUSIVE,), (), (16351000,)),
        ("CURRENT_PORTION", (DUE,), (), (1739000,)),
        ("RESTRICTED_COMPONENT", (RESTRICTED_CURRENT,), (), (38000,)),
    )),
    "AME": ("0001037868-26-000196", (
        ("CURRENT_TOTAL_BALANCE", (CURRENT_TOTAL,), (), (639822,)),
        ("NONCURRENT_BALANCE", (NONCURRENT,), (), (6029565,)),
    )),
    "ULTA": ("0001104659-26-134326", (
        ("LOAN_AND_SPACE_NK", (SHORT,), (), (649000, 51427)),
    )),
    "JKHY": ("0000779152-26-000098", (
        ("NONCURRENT_BALANCE", (NONCURRENT,), (), (85000,)),
    )),
    "CTSH": ("0001058290-26-000041", (
        ("CURRENT_MATURITIES", (SHORT,), (), (0,)),
        ("REVOLVER_TERM_AND_COSTS", (NONCURRENT,), (), (1000000, 553000, -1000)),
    )),
    "GEN": ("0000849399-26-000083", (
        ("CASH_AND_EQUIVALENTS", ("Cash", EQUIVALENTS), (), (420000, 163000)),
        ("RESTRICTED_COMPONENT", (RESTRICTED,), (), (6000,)),
        ("TERM_LOANS_AND_SENIOR_NOTES", (PRINCIPAL,), (), (5735000, 2450000)),
    )),
    "WAB": ("0001628280-26-066629", (
        ("CASH_WITH_RESTRICTIONS", (COMBINED_CASH,), (), (489000,)),
        ("RESTRICTED_COMPONENT", (RESTRICTED,), (), (11000,)),
        ("TOTAL_INCLUDING_RECEIVABLES_PROGRAM", (TOTAL,), (), (6379000,)),
    )),
    "NDSN": ("0000072331-26-000054", (
        ("FEES_DISCOUNT_AND_SWAP", (PRINCIPAL,), (TOTAL,), (12795, 1782, -884)),
        ("SEPARATE_FINANCE_LEASES", (LC, LN), (), (9920, 8758)),
    )),
    "PPG": ("0000079879-26-000318", (
        ("EXCLUDED_BORROWINGS", (SHORT,), (), (4000,)),
        ("EXCLUDED_FINANCE_LEASES", (LEASE,), (), (6000,)),
    )),
    "AON": ("0001628280-26-067879", (
        ("CURRENT_NOTES", (CURRENT_TOTAL,), (), (1722000,)),
        ("NONCURRENT_NOTES", (NONCURRENT,), (), (26319000,)),
    )),
    "AMAT": ("0001628280-26-058235", (
        ("CURRENT_NET_COSTS", (CURRENT,), (), (1200000, -1000)),
        ("COMMERCIAL_PAPER", (SHORT,), (CURRENT,), (100000,)),
        ("DISCOUNT_COSTS_AND_SWAP", (NONCURRENT,), (), (5300000, -11000, -29000, -15000)),
    )),
    "MSFT": ("0001193125-26-436133", (
        ("HEDGE_AND_EXCHANGE_PREMIUM", (PRINCIPAL,), (TOTAL, DISCOUNT, PREMIUM), (4000,)),
        ("LEASES_OUTSIDE_DEBT", (LEASE,), (), (5005000, 65968000)),
    )),
    "PYPL": ("0001633917-26-000088", (
        ("COMMERCIAL_PAPER", (CURRENT_TOTAL,), (CURRENT,), (200000,)),
        ("NOTES_PAIDY_OTHER", (TOTAL,), (), (12735000, 572000, 46000)),
        ("UNAMORTIZED_COSTS", (TOTAL,), (CURRENT, NONCURRENT), (81000,)),
    )),
    "ZTS": ("0001555280-26-000050", (
        ("DISCOUNT_AND_SWAP", (PRINCIPAL, UNAMORTIZED, SWAP), (CURRENT, NONCURRENT), (0,)),
    )),
}
REVIEWED = {
    "IEX": ((CURRENT, NONCURRENT), (((TOTAL, GD_COST), (CURRENT, NONCURRENT)),), ()),
    "GD": ((CURRENT_TOTAL, NONCURRENT), (
        ((GD_NET,), (CURRENT_TOTAL, NONCURRENT)), ((GROSS,), (GD_NET, GD_COST)),
        ((GD_LONG,), (NONCURRENT,))), ()) ,
    "IBM": ((SHORT, NONCURRENT), (((NONCURRENT,), (INCLUSIVE,)),), ((DUE, SHORT),)),
    "CINF": (("NotesPayable", INCLUSIVE), (), ((TOTAL, INCLUSIVE),)),
    "NXPI": ((ALL,), (((CURRENT_TOTAL,), (DUE,)), ((ALL,), (DUE, INCLUSIVE)),
                      ((FACE,), (ALL, DISCOUNT))), ()),
    "CTAS": ((CURRENT, NONCURRENT), (((TOTAL,), (NONCURRENT,)),), ()),
    "NOC": ((CURRENT, NONCURRENT), (), ()),
    "ROL": ((SHORT, TOTAL), (((PRINCIPAL,), (TOTAL, COST, OFFSET)),), ()),
    "MDLZ": ((SHORT, DUE, INCLUSIVE),
             (((COMBINED_CASH,), (CASH_INCLUDING_DISCONTINUED, RESTRICTED_CURRENT)),), ()),
    "AME": ((CURRENT_TOTAL, NONCURRENT), (), ()),
    "ULTA": ((SHORT,), (), ()),
    "JKHY": ((NONCURRENT,), (), ()),
    "CTSH": ((SHORT, NONCURRENT), (), ()),
    "GEN": ((CURRENT, NONCURRENT), (((TOTAL,), (CURRENT, NONCURRENT)), ((PRINCIPAL,), (TOTAL, DISCOUNT)),
                                      ((COMBINED_CASH,), ("Cash", EQUIVALENTS, RESTRICTED))), ()),
    "WAB": ((CURRENT, NONCURRENT), (((TOTAL,), (CURRENT, NONCURRENT)),), ()),
    "NDSN": ((TOTAL, LC, LN), (((TOTAL,), (CURRENT, NONCURRENT, CP)),), ()),
    "PPG": ((CURRENT_TOTAL, NONCURRENT), (((TOTAL, SHORT, LEASE), (CURRENT_TOTAL, NONCURRENT)),), ()),
    "AON": ((CURRENT_TOTAL, NONCURRENT), (), ()),
    "AMAT": ((SHORT, NONCURRENT), (), ((CURRENT, SHORT),)),
    "MSFT": ((TOTAL, LEASE), (((TOTAL,), (CURRENT, NONCURRENT)),), ()),
    "PYPL": ((CURRENT_TOTAL, NONCURRENT, LEASE), (((LEASE,), (LC, LN)),), ()),
    "ZTS": ((CURRENT, NONCURRENT), (), ()),
    # WDC's entire remaining debt matures within the year.
    "WDC": ((CURRENT,), (((PRINCIPAL,), (CURRENT, DISCOUNT)),), ()),
    # CSGP presents lease obligations separately from net senior notes.
    "CSGP": ((NONCURRENT, LEASE), (
        ((LEASE,), (LC, LN)), ((TOTAL,), (NONCURRENT, DISCOUNT))), ()),
    # AMT includes leases in the total before deducting the current portion.
    "AMT": ((DUE, INCLUSIVE), (((DUE,), (CURRENT,)),), ()),
    # TRGP includes current and noncurrent finance leases in total debt.
    "TRGP": ((TOTAL,), (
        ((LEASE,), (LC, LN)), ((INCLUSIVE, ISSUE_COSTS), (PRINCIPAL, LN))), ()),
    # COST and CRM report lease liabilities separately from debt.
    "COST": ((CURRENT, NONCURRENT, LEASE), (((LEASE,), (LC, LN)),), ()),
    "CRM": ((TOTAL, LEASE), (((TOTAL,), (CURRENT, NONCURRENT)),), ()),
    # FISV's debt table already includes financing leases. The current
    # total is duplicated. CASY includes leases in the maturity schedule.
    "FISV": ((DUE, INCLUSIVE), (((DUE,), (CURRENT_TOTAL,)),), ()),
    # KDP classifies both lease liabilities in other liabilities. Current
    # debt already includes the current maturities of long-term obligations.
    "KDP": ((CURRENT_TOTAL, NONCURRENT, LEASE),
            (((LEASE,), (LC, LN)),), ((CURRENT, CURRENT_TOTAL),)),
    # MPC includes finance leases in the debt note. DebtCurrent is a duplicate.
    "MPC": ((DUE, INCLUSIVE), (((DUE,), (CURRENT_TOTAL,)),), ()),
    # DPZ discloses both lease amounts inside the respective debt lines.
    "DPZ": ((DUE, INCLUSIVE), (((LEASE,), (LC, LN)),), ((LC, DUE), (LN, INCLUSIVE))),
    # PH balance sheet combines notes payable and current maturities.
    # Finance leases already form part of total long-term debt.
    "PH": ((DUE, INCLUSIVE), (((TOTAL,), (CURRENT_TOTAL, INCLUSIVE)),),
           ((CP, DUE), (CURRENT_TOTAL, DUE))),
    # TYL reports no finance leases. The 2031 convertible is net of issue costs.
    "TYL": ((GROSS,), (((PRINCIPAL,), (GROSS, DISCOUNT)),), ()),
    # AZO separates finance leases from net debt on the balance sheet.
    "AZO": ((NONCURRENT, LEASE), (
        ((LEASE,), (LC, LN)), ((GROSS,), (PRINCIPAL,)), ((GROSS,), (NONCURRENT, DISCOUNT))), ()),
    # WMT labels only the long-term roll-forward with the combined debt tag.
    # Short-term borrowings and both finance lease lines sit outside that table.
    "WMT": ((GROSS, SHORT, LC, LN), (((GROSS,), (CURRENT, NONCURRENT)),), ()),
    # GWW 0000277135-26-000090, debt note. Commercial paper (225m)
    # is part of "commercial paper and other" (227m), not incremental.
    "GWW": ((TOTAL,), (((TOTAL,), (CURRENT, NONCURRENT)),), ((CP, CURRENT),)),
    # Balance sheet, debt note and principal bridge for these pinned filings.
    "PNR": ((TOTAL,), (((TOTAL,), (NONCURRENT,)), ((PRINCIPAL,), (TOTAL, ISSUE_COSTS))), ()),
    "MGM": ((TOTAL, LEASE), (
        ((TOTAL,), (NONCURRENT,)), ((PRINCIPAL,), (TOTAL, DISCOUNT)), ((LEASE,), (LC, LN))), ()),
    "ETN": ((TOTAL, SHORT), (((TOTAL,), (DUE, INCLUSIVE)),), ()),
    "CRH": ((TOTAL, SHORT, LC, LN), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((CURRENT_TOTAL,), (CURRENT, SHORT))), ()),
    "AVGO": ((TOTAL,), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((CURRENT,), (CURRENT_TOTAL,)), ((NONCURRENT,), (INCLUSIVE,)),
        ((PRINCIPAL,), (GROSS,)), ((GROSS, DISCOUNT), (TOTAL,))), ()),
    "LYV": ((GROSS,), (
        ((GROSS,), (DUE, INCLUSIVE)), ((PRINCIPAL,), (GROSS, DISCOUNT))), ()),
    "LVS": ((FULL,), (
        ((FULL,), (DUE, INCLUSIVE)),
        (("lvs:LongTermDebtAndLeaseObligationIncludingCurrentMaturitiesGross",), (FULL, DISCOUNT))), ()),
    "TSLA": (("tsla:LongTermDebtAndFinanceLeasesCurrent", "tsla:LongTermDebtAndFinanceLeasesNoncurrent"), (
        (("tsla:LongTermDebtAndFinanceLeasesCurrent",), (CURRENT_TOTAL, LC)),
        (("tsla:LongTermDebtAndFinanceLeasesNoncurrent",), (TOTAL, LN))), ()),
    "PM": ((FULL, SHORT), (((FULL,), (DUE, INCLUSIVE)),), ((LEASE, FULL),)),
    "TDG": ((TOTAL, BANK), (
        ((TOTAL,), (CURRENT, INCLUSIVE)), ((LEASE,), (LC, LN)), ((PRINCIPAL,), ("DebtInstrumentFaceAmount", LEASE))),
        ((LC, CURRENT), (LN, INCLUSIVE))),
    "NTAP": ((TOTAL,), (((TOTAL,), (CURRENT, NONCURRENT)),), ()),
    "SOLV": ((GROSS,), (
        ((GROSS,), (CURRENT_TOTAL, NONCURRENT)),
        ((CURRENT_TOTAL,), ("solv:ShortTermDebtAndLongTermDebtCurrentMaturities",))), ((LN, NONCURRENT),)),
    "VMC": ((TOTAL, SHORT, LC, LN), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((PRINCIPAL,), (TOTAL, DISCOUNT)), ((GROSS,), (PRINCIPAL,))), ()),
    "FSLR": ((GROSS, LEASE), (
        ((GROSS,), (CURRENT_TOTAL, NONCURRENT)), ((GROSS,), ("fslr:TotalDebtPrincipal",)),
        ((LEASE,), (LC, LN))), ()),
    # Carrying value, exact identities, and nested items already included.
    "AXON": ((TOTAL,), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((CURRENT,), ("NotesPayableCurrent",)),
        ((NONCURRENT,), ("LongTermNotesPayable",)), ((PRINCIPAL,), (TOTAL, DISCOUNT))), ()),
    "CNC": ((ALL,), (((ALL,), (CURRENT, NONCURRENT)),), ()),
    "DGX": ((TOTAL,), (((TOTAL,), (CURRENT, NONCURRENT)), ((INCLUSIVE,), (NONCURRENT,))), ()),
    "CAH": (("cah:CarryingAmountofLongTermandotherShortTermBorrowings",), (
        (("cah:CarryingAmountofLongTermandotherShortTermBorrowings",), (DUE, INCLUSIVE)),), ()),
    "MCK": ((TOTAL,), (((TOTAL,), (DUE, INCLUSIVE)),), ()),
    "DVA": ((FULL,), (((FULL,), (DUE, INCLUSIVE)),), ()),
    "LHX": ((FULL,), (
        ((FULL,), (DUE, INCLUSIVE)), ((INCLUSIVE,), (NONCURRENT,)),
        ((FULL, DISCOUNT), (PRINCIPAL, "hrs:FinancingLeaseLiabilityAndOtherDebt"))), ()),
    "RSG": ((FULL,), (
        ((FULL,), (DUE, INCLUSIVE)),
        (("rsg:DebtLongTermAndShortTermCombinedAmountGrossAndLeaseObligation",),
         (FULL, UNAMORTIZED))), ()),
    "EBAY": ((ALL,), (
        ((ALL,), (CURRENT_TOTAL, INCLUSIVE)),
        ((CURRENT_TOTAL, "ebay:DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNetCurrent"),
         (CURRENT, "LongTermCommercialPaperCurrent", "OtherShortTermBorrowings"))), ()),
    # Current maturities within the long-term total. Separate short debt is additive.
    "RTX": ((FULL, SHORT), (
        ((FULL,), (DUE, INCLUSIVE)), ((FULL, DISCOUNT), (PRINCIPAL,))), ()),
    "CMI": ((PRINCIPAL,), (
        ((ALL,), (CURRENT, INCLUSIVE)), ((PRINCIPAL,), (ALL, BANK, CP))), ((LEASE, ALL),)),
    # Finance leases already included in the debt subtotal.
    "ALB": ((TOTAL,), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((LEASE,), (LC, LN))), ((LC, CURRENT), (LN, NONCURRENT))),
    "PWR": ((FULL,), (
        ((FULL,), (DUE, INCLUSIVE)), ((DUE,), (CURRENT_TOTAL,))), ((LEASE, FULL),)),
    "BBY": ((ALL,), (
        ((ALL,), (DUE, INCLUSIVE)),
        ((ALL, DISCOUNT),
         ("bby:LongTermDebtExcludingDebtDiscountsAndIssuanceCostsAndFinancingAndCapitalLeaseObligations",
          LEASE))), ()),
    "LII": ((ALL,), (((ALL,), (CP, DUE, INCLUSIVE)),), ((LC, DUE), (LN, INCLUSIVE))),
    "OXY": ((FULL,), (
        ((FULL,), (DUE, INCLUSIVE)), ((NONCURRENT,), (INCLUSIVE,)), ((FULL,), (TOTAL, LC, LN)),
        ((DUE,), (LC, "oxy:LongTermDebtCurrentMaturitiesExcludingFinanceLeases"))), ((LN, INCLUSIVE),)),
    "MU": ((ALL,), (
        ((ALL,), (CURRENT_TOTAL, INCLUSIVE)), ((LEASE,), (LC, LN)), ((CURRENT_TOTAL,), (LC,)),
        ((ALL,), (TOTAL, LEASE)), (("mu:LongTermDebtGrossAndFinanceLeaseLiability",), (ALL, DISCOUNT))), ()),
    "TMO": ((TOTAL, LEASE), (
        ((TOTAL, LEASE), (CURRENT_TOTAL, INCLUSIVE)), ((PRINCIPAL,), (TOTAL, COST, UNAMORTIZED))), ()),
    # These notes classify finance leases outside borrowings.
    "FICO": ((TOTAL, LEASE), (((TOTAL,), (CURRENT, NONCURRENT)), ((LEASE,), (LC, LN))), ()),
    "JBL": ((TOTAL, LEASE), (((TOTAL,), (CURRENT, NONCURRENT)), ((LEASE,), (LC, LN))), ()),
    "WST": ((TOTAL, LEASE), (
        ((TOTAL,), (CURRENT, NONCURRENT)), ((LEASE,), (LC, LN)), ((PRINCIPAL,), (TOTAL, ISSUE_COSTS))), ()),
    # An aggregate conflict can only be cleared by a full face-to-book bridge.
    "ON": ((FULL, LC, LN), (
        ((FULL,), (CURRENT, NONCURRENT)), ((TOTAL,), (PRINCIPAL,)),
        ((PRINCIPAL,), (FULL, COST, OFFSET))), ()),
    "CCL": ((FULL,), (
        ((FULL,), (CURRENT, NONCURRENT)), ((TOTAL,), (GROSS,)), ((GROSS,), (FULL, COST))), ()),
}
POLICIES["CASY"] = "casy"
POLICIES.update(dict.fromkeys(REVIEWED, "reviewed"))
POLICIES.update(dict.fromkeys(("COHR", "SNPS", "FIX", "SBAC", "TDY", "EQT", "VRT"),
                              "maturities"))
EXPLICIT_ZERO = {"SOLV", "RTX", "NTAP", "ZTS"}
EXTRA_TAGS = {
    symbol: {tag for pair in equations for side in pair for tag in side}
            | {tag for pair in nested for tag in pair} | set(carrying)
    for symbol, (carrying, equations, nested) in REVIEWED.items()
}
for _symbol, (_, _bridges) in NOTE_BRIDGES.items():
    EXTRA_TAGS[_symbol].update(tag for _, left, right, _ in _bridges for tag in left + right)
EXTRA_TAGS["CTAS"].add(GROSS)
CUSTOM.update(tag for tags in EXTRA_TAGS.values() for tag in tags if ":" in tag)



# Consolidated carrying amounts in USD thousands, never fair values.
# Each rule is scoped to one filing in the hashed SEC manifest.
LIQUID = "CashCashEquivalentsAndShortTermInvestments"
OTHER = "OtherBorrowings"
LOT = {
    "LOW": ("0000060667-26-000130", {DUE: 3070000, INCLUSIVE: 34478000}, CASH, 3428000),
    "UNP": ("0000100885-26-000321", {DUE: 1289000, INCLUSIVE: 29035000, CP: 0}, CASH, 2211000),
    "NSC": ("0001628280-26-066836", {DUE: 649000, INCLUSIVE: 15964000}, CASH, 1598000),
    "BSX": ("0000885725-26-000070", {CURRENT_TOTAL: 1044000, INCLUSIVE: 10909000}, CASH, 609000),
    "VRSN": ("0001014473-26-000039", {"SeniorLongTermNotes": 1785900}, CASH, 206800),
    "DHI": ("0000882184-26-000157", {"NotesPayable": 6053900}, CASH, 2060400),
    "TGT": ("0000027419-26-000053", {DUE: 1143000, INCLUSIVE: 14187000}, LIQUID, 4464000),
    "CMG": ("0001058090-26-000104", {}, CASH, 634210),
    "ALGN": ("0001097149-26-000081", {}, CASH, 1144931),
    "LULU": ("0001397187-26-000150", {OTHER: 0, SHORT: 0}, COMBINED_CASH, 1159872),
}
DISCLOSURES = {
    "CMG": ("no outstanding borrowings under the credit facility and were in compliance with all covenants as of September 30, 2026",),
    "ALGN": ("As of September 30, 2026, we had no outstanding borrowings under the facility",),
    "LULU": ("Cash and cash equivalents $ 1,159,872",
             "no borrowings outstanding under this credit facility other than",
             "no borrowings or guarantees outstanding"),
    "TGT": ("Cash and cash equivalents $ 4,464", "There was no commercial paper outstanding"),
    "UNP": ("Debt $ 30,324",),
    "NSC": ("including current maturities $ ( 16,613",),
}
for _symbol, (_, _legs, _cash, _) in LOT.items():
    POLICIES[_symbol] = "lot"
    EXTRA_TAGS[_symbol] = set(_legs) | {_cash}


def _require(test, reason):
    if not test:
        raise ValueError(reason)


def _confirm_no_paper(root, symbol):
    text = " ".join(" ".join(root.itertext()).split())
    _require(NO_PAPER_NOTES[symbol] in text, "NO_PAPER_DISCLOSURE_MISMATCH")


def _values(statement, source, tags, *, signed_discount=False, negative_tags=frozenset(), symbol=None):
    _require(b"<!DOCTYPE" not in statement.upper(), "UNSAFE_DOCUMENT")
    root = ElementTree.fromstring(statement)
    if symbol in DISCLOSURES:
        text = " ".join(" ".join(root.itertext()).split())
        _require(all(note in text for note in DISCLOSURES[symbol]), "LOT_DISCLOSURE")
    if symbol in NO_PAPER_NOTES:
        _confirm_no_paper(root, symbol)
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
        fmt = fact.get("format", "").split(":")[-1]
        if fact.get("format") == "ixt:fixed-zero" and number in ("—", "–", "-"):
            number, fmt = "0", ""
        if (symbol == "LULU" and tag in (OTHER, SHORT) and number == "no"
                and fact.get("format") == "ixt:fixed-zero" and fact.get("scale") == "0"):
            number, fmt = "0", ""
        if tag == CP and fact.get("format") in ("ixt:fixed-zero", "ixt-sec:numwordsen") and number == "no":
            number, fmt = "0", ""
        negative = (signed_discount and tag == DISCOUNT) or tag in negative_tags
        _require(fact.get("unitRef") in units and fact.get("scale", "0") in ("0", "3", "6", "9")
                 and fact.get("id") and fact.get("sign") == ("-" if negative else None)
                 and fmt in ("", "num-dot-decimal", "numdotdecimal")
                 and re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", number),
                 "INVALID_AMOUNT_OR_UNIT")
        value = Decimal(number.replace(",", "")) * 10**int(fact.get("scale", "0"))
        if negative:
            value = -value
        # GD also prints a rounded liquidity figure in billions.
        if symbol == "GD" and tag == CASH and fact.get("scale") == "9":
            _require(value == 4400000000 and fact.get("decimals") == "-8", "GD_ROUNDED_CASH")
            continue
        _require(amounts.setdefault(tag, value) == value, "AMBIGUOUS_AMOUNT")
        refs.setdefault(tag, []).append(fact.get("id"))
    return amounts, context, refs


def _reconcile(symbol, values):
    policy = POLICIES[symbol]
    required = set()
    checked = set()

    def amount(tag):
        _require(tag in values and values[tag].is_finite() and
                 (values[tag] < 0 if tag in NEGATIVE_TAGS.get(symbol, ()) else values[tag] >= 0),
                 "MISSING_OR_INVALID_AMOUNT")
        required.add(tag)
        return values[tag]

    def match(a, b, label):
        _require(a == b, label)
        checked.add(label)

    if policy == "lot":
        _, legs, cash_tag, expected = LOT[symbol]
        _require(sum(legs.values()) > 0 or symbol in DISCLOSURES, "NO_ZERO_PROOF")
        match(amount(cash_tag), expected * 1000, "CASH_ON_BALANCE_SHEET")
        for tag, value in legs.items():
            match(amount(tag), value * 1000, "CARRYING_" + tag)
        _require(required == set(values), "UNEXPLAINED_COMPONENT")
        gross = sum((amount(t) for t in legs), Decimal(0))
        if symbol in DISCLOSURES:
            checked.add("FILING_DISCLOSURES")
        return gross, gross - amount(cash_tag), sorted(checked)
    if policy == "wsm":
        match(amount(CASH), Decimal(991634000), "WSM_CASH")
        gross = Decimal(0)
    elif policy == "casy":
        gross = amount(CURRENT) + amount(NONCURRENT)
        match(gross, Decimal(2431527000), "CARRYING_SPLIT")
        match(amount(LEASE), Decimal(114494000), "INCLUDED_FINANCE_LEASE")
    elif policy == "reviewed":
        if symbol == "IEX":
            match(amount(CASH), Decimal(602100000), "IEX_CASH")
        if symbol == "GD":
            match(amount(CASH), Decimal(4388000000), "GD_CASH")
        if symbol == "CTAS":
            # The fair value disclosure prints principal in tenths of a
            # million. The balance sheet keeps both net amounts in thousands.
            principal = amount(CURRENT) + amount(NONCURRENT) + Decimal(7705000)
            match(amount(GROSS), principal.quantize(Decimal("1E5"), rounding=ROUND_HALF_UP),
                  "PRINCIPAL_AT_PRINTED_PRECISION")
        if symbol == "GWW":
            _require((amount(CP), amount(CURRENT), amount(NONCURRENT), amount(TOTAL)) ==
                     (225000000, 227000000, 2458000000, 2685000000), "GWW_NOTE_MISMATCH")
        carrying, equations, nested = REVIEWED[symbol]

        def subtotal(tags):
            _require(tags and len(tags) == len(set(tags)), "INVALID_SUBTOTAL")
            return sum(amount(t) for t in tags)

        for index, (left, right) in enumerate(equations):
            match(subtotal(left), subtotal(right), "CARRYING_SPLIT" if not index else f"BRIDGE_{index}")
        for part, parent in nested:
            _require(amount(part) <= amount(parent), "COMPONENT_OUTSIDE_SUBTOTAL")
            checked.add(f"INCLUDED_{part}")
        if symbol in NOTE_BRIDGES:
            for label, left, right, adjustments in NOTE_BRIDGES[symbol][1]:
                _require(not set(left).intersection(right) and adjustments, "INVALID_BRIDGE")
                match(subtotal(left) - (subtotal(right) if right else Decimal(0)),
                      Decimal(sum(adjustments)) * 1000, label)
        # Dollar amounts from the accession-bound financing tables.
        if symbol == "COST":
            match(amount(PRINCIPAL), amount(CURRENT) + amount(NONCURRENT) + Decimal(13000000),
                  "UNAMORTIZED_COSTS")
        if symbol == "CRM":
            match(amount(PRINCIPAL), amount(TOTAL) + Decimal(205000000), "FACE_TO_BOOK")
        if symbol == "AMT":
            match(amount(DUE) + amount(INCLUSIVE), Decimal(37578700000), "NOTE_TOTAL")
            match(amount(LEASE), Decimal(14200000), "INCLUDED_FINANCE_LEASE")
        if symbol == "TRGP":
            # 451m securitization outstanding plus current finance leases.
            match(amount(TOTAL), amount(INCLUSIVE) + amount(LC) + Decimal(451000000), "CURRENT_SPLIT")
        if symbol == "PH":
            _require(amount(CP) + amount(CURRENT_TOTAL) <= amount(DUE),
                     "NOTES_AND_MATURITIES_OUTSIDE_CURRENT")
        if symbol in EXPLICIT_ZERO:
            match(amount(CP), Decimal(0), "EXPLICIT_NO_COMMERCIAL_PAPER")
        gross = subtotal(carrying)
    elif policy in ("current", "maturities"):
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
    if symbol == "MDLZ":
        cash = amount(CASH_INCLUDING_DISCONTINUED)
        checked.add("EXCLUDE_RESTRICTED_CASH")
    elif symbol in ("WAB", "GEN"):
        # Both filings put restricted funds on the same line as available cash.
        cash = amount(COMBINED_CASH) - amount(RESTRICTED)
        _require(cash >= 0, "RESTRICTED_ABOVE_TOTAL")
        checked.add("EXCLUDE_RESTRICTED_CASH")
    else:
        cash = amount(CASH)
    _require(required == set(values), "UNEXPLAINED_COMPONENT")
    return gross, gross-cash, sorted(checked)


def _review(directory, facts, issuer, row, session, source):
    from .coverage import instant, ACCESSION
    symbol = row["symbols"][0]
    acc = source["accession"]
    if symbol == "WSM":
        _require(acc == "0000719955-26-000248" and source["sha"] == "1523e5cd1d1ed1ade868231683278edeb31255e8ef4b4ad4f6c5f5cb5622634d" and source["report"] == "2026-11-01", "WSM_FILING")
    reviewed_accessions = {"KDP": "0001418135-26-000066", "MPC": "0001510295-26-000071",
                           "DPZ": "0001286681-26-000040", "PH": "0000076334-26-000172",
                           "WMT": "0000104169-26-000174", "AZO": "0001104659-26-118791",
                           "TYL": "0000860731-26-000058"}
    reviewed_accessions.update({'COST': '0000909832-26-000093', 'CRM': '0001108524-26-000260', 'CASY': '0000726958-26-000094', 'FISV': '0000798354-26-000042'})
    reviewed_accessions.update({
        "AMT": "0001053507-26-000157",
        "TRGP": "0001193125-26-449541",
        "CSGP": "0001057352-26-000083",
        "WDC": "0001628280-26-066933",
    })
    reviewed_accessions.update({s: a for s, (a, _) in NOTE_BRIDGES.items()})
    reviewed_accessions.update({s: rule[0] for s, rule in LOT.items()})
    if symbol in reviewed_accessions:
        _require(acc == reviewed_accessions[symbol], "NOTE_FILING_MISMATCH")
    if symbol == "GWW":
        _require(acc == "0000277135-26-000090" and source["report"] == "2026-09-30",
                 "GWW_FILING_MISMATCH")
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
    tags = STANDARD | CUSTOM | EXTRA_TAGS.get(symbol, set())
    if symbol in ("RCL", "PTC"):
        tags.add(ISSUE_COSTS)
    if symbol in ("DELL", "INTU", "TEL"):
        tags.add(DISCOUNT)
    if symbol in ("DELL", "INTU", "CRM", "COST"):
        tags.add(PRINCIPAL)
    values, context, refs = _values(raw, source, tags, symbol=symbol, negative_tags=NEGATIVE_TAGS.get(symbol, ()))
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
    if symbol in NO_PAPER_NOTES:
        checks.append("ZERO_DRAW_CONFIRMED_IN_DATED_NOTE")
    return dict(accession=acc, end=end, local_available=max(instant(source["observed"]),
                instant(issuer["observed"])).isoformat(), net_debt_usd=str(net), carrying_usd=str(gross),
                gross_evidence={k: str(v) for k, v in values.items()}, context=context, refs=refs,
                checks=checks, reason="REVIEWED_BALANCE_AND_NOTE", paper_eligible=False)


class Batch:
    def __init__(self, directory, facts, *, prospective=False):
        self.prospective = prospective
        self.directory, self.facts = directory, facts
        data = (directory/"sources.json").read_bytes()
        _require(sha256(data).hexdigest() in (MANIFEST, EXTENDED_MANIFEST), "BATCH_MANIFEST_DIGEST")
        self.sources = json.loads(data)

    def apply(self, issuer, row, session):
        from .coverage import sensitivity
        if row["scenarios"] or len(row["blockers"]) != 1 or not row["blockers"][0].startswith("DEBT_"):
            return
        symbol = row["symbols"][0]
        source = self.sources.get(symbol)
        if symbol in LOT and not self.prospective:
            return "UNRECONCILED_PRESENTATION"
        if not source or symbol not in POLICIES:
            return "NO_PRIMARY_REVIEW" if not source else "UNRECONCILED_PRESENTATION"
        expected = (("DEBT_AGGREGATE_MISMATCH",) if symbol in ("CCL", "ON", "PYPL", "NDSN", "IEX") else
                    ("DEBT_UNRESOLVED", "DEBT_UNMODELED_DEBT_COMPONENT"))
        _require(row["blockers"][0] in expected, "UNSUPPORTED_BLOCKER")
        evidence = _review(self.directory, self.facts, issuer, row, session, source)
        row["debt_review"] = dict(source=source, evidence=evidence)
        row["scenarios"] = sensitivity(row["fcf"]["free_cash_flow_usd"], float(evidence["net_debt_usd"]),
                                       row["shares"]["value"], row["quote"]["close"])
        return "RECONCILED"
