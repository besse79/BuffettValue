from unittest import TestCase
from buffettvalue.fundamentals import fundamental_quality
from test_fundamentals import synthetic_companyfacts


class InvestedCapitalTests(TestCase):
    def setUp(self):
        self.document = synthetic_companyfacts()
        self.gaap = self.document["facts"]["us-gaap"]
        income = self.rows("OperatingIncomeLoss")[-1]
        for tag, value in (
            ("IncomeTaxExpenseBenefit", 20),
            ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", 100),
        ):
            self.gaap[tag] = {"units": {"USD": [dict(income, val=value)]}}
        for tag, value in (("LongTermDebtCurrent", 10), ("LongTermDebtNoncurrent", 50),
                           ("CashAndCashEquivalentsAtCarryingValue", 20)):
            self.gaap[tag] = {"units": {"USD": [
                dict(row, val=value) for row in self.rows("StockholdersEquity")[-2:]]}}

    def rows(self, tag):
        return self.gaap[tag]["units"]["USD"]

    def latest(self):
        return fundamental_quality(self.document, "2025-03-01")["latest"]

    def test_quality_and_effective_tax_rate(self):
        item = self.latest()
        self.assertAlmostEqual(item["roic"], 96 / 445)
        self.assertAlmostEqual(item["roe"], 82 / 405)
        self.assertAlmostEqual(item["cash_conversion"], 180 / 82)

    def test_gap_cannot_reuse_an_old_equity_balance(self):
        self.rows("OperatingIncomeLoss").pop(-2)
        self.assertAlmostEqual(self.latest()["roe"], 82 / 405)
        self.rows("StockholdersEquity")[-1]["end"] = "2022-12-31"
        self.assertIsNone(self.latest()["roe"])
        self.assertIsNone(self.latest()["roic"])

    def test_tax_conflict_and_missing_debt(self):
        tax = self.rows("IncomeTaxExpenseBenefit")
        tax.append(dict(tax[0], val=10))
        self.assertIsNone(self.latest()["roic"])
        tax.pop()
        self.rows("LongTermDebtCurrent")[-1]["accn"] = "another"
        self.assertIsNone(self.latest()["roic"])
        self.assertIsNotNone(self.latest()["roe"])


class QuarterTests(TestCase):
    def test_quarter_is_neither_ytd_nor_a_partial_amendment(self):
        from datetime import date
        from buffettvalue.fundamentals import quarterly_margins
        doc = synthetic_companyfacts()
        gaap = doc["facts"]["us-gaap"]
        for tag in ("OperatingIncomeLoss", "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "NetIncomeLoss"):
            rows = gaap[tag]["units"]["USD"]
            q = dict(rows[-1], start="2025-04-01", end="2025-06-30", filed="2025-07-12",
                     form="10-Q", accn="0000001234-25-000007")
            rows += [q, dict(q, start="2025-01-01", val=999)]
        self.assertIsNone(quarterly_margins(doc, date(2025, 7, 11)))
        self.assertAlmostEqual(quarterly_margins(doc, date(2025, 8, 1))["net_margin"], 82/700)
        rows.append(dict(q, filed="2025-07-31", form="10-Q/A", accn="0000001234-25-000008"))
        self.assertIsNone(quarterly_margins(doc, date(2025, 8, 1)))
