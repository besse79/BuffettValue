from datetime import date
from unittest import TestCase
from buffettvalue.coverage import assess, filing_view, sensitivity
from test_fundamentals import synthetic_companyfacts


class CoverageTests(TestCase):
    def setUp(self):
        doc = synthetic_companyfacts()
        self.issuer = dict(cik=1234567, symbols=["TST"], rows=[], timeline={},
                           observed="2025-05-01T10:00:00Z",
                           facts=dict(cik="1234567", sha256="a"*64, observed_at="2025-05-01T09:00:00Z"))
        for tag, facts in doc["facts"]["us-gaap"].items():
            for row in facts["units"]["USD"]:
                accepted = row["filed"] + "T19:00:00Z"
                self.issuer["timeline"][row["accn"]] = dict(day=row["filed"], accepted=accepted,
                                                             form=row["form"])
                self.issuer["rows"].append(["us-gaap", tag, "USD", row.get("start", ""),
                                            row["end"], accepted, row["accn"], [row["val"]], []])

    def test_receipt_must_precede_session_and_exploration_stays_separate(self):
        strict = assess(self.issuer, None, date(2025, 5, 1))
        self.assertIn("SEC_NOT_OBSERVED", strict["blockers"])
        study = assess(self.issuer, None, date(2025, 5, 1), acceptance_only=True)
        self.assertEqual(study["latest"]["period_end"], "2024-12-31")
        self.assertIn("SHARES_MISSING", study["blockers"])
        self.assertIn("DEBT_MISSING", study["blockers"])
        self.assertFalse(study["paper_eligible"])
        self.assertFalse(study["scenarios"])

    def test_same_day_filing_and_tampered_timestamp(self):
        result = assess(self.issuer, None, date(2025, 2, 15), acceptance_only=True)
        self.assertEqual(result["latest"]["period_end"], "2023-12-31")
        self.issuer["rows"][0][5] = "2024-03-01T18:00:00Z"
        with self.assertRaises(ValueError):
            filing_view(self.issuer, date(2025, 5, 2))

    def test_stress_order_and_negative_intrinsic(self):
        values = sensitivity(100, 0, 100, 10)
        low, base, high = (v["intrinsic_per_share"] for v in values.values())
        self.assertLess(low, base)
        self.assertLess(base, high)
        self.assertIsNone(sensitivity(100, 100000, 100, 10)["central"]["margin_of_safety"])


class DebtReviewTests(TestCase):
    def test_components_are_not_counted_twice(self):
        from buffettvalue.debt_review import _net_debt
        values = dict(CashAndCashEquivalentsAtCarryingValue="8", DebtCurrent="4",
                      LongTermDebtNoncurrent="20", DebtLongtermAndShorttermCombinedAmount="24",
                      ShortTermBorrowings="3", LongTermDebtCurrent="1")
        self.assertEqual(_net_debt(values), 16)
        with self.assertRaises(ValueError):
            _net_debt(dict(values, DebtCurrent="5"))

    def test_zero_debt_and_missing_components(self):
        from buffettvalue.debt_review import _net_debt
        values = dict(CashAndCashEquivalentsAtCarryingValue="10", DebtCurrent="0",
                      LongTermDebt="10", DebtLongtermAndShorttermCombinedAmount="10")
        self.assertEqual(_net_debt(values), 0)
        del values["DebtLongtermAndShorttermCombinedAmount"]
        with self.assertRaises(ValueError):
            _net_debt(values)

    def test_substituted_archive_rejected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from buffettvalue.debt_review import load_reviews
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/"sources.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "digest"):
                load_reviews(directory)

    def test_equal_subtotals_are_not_generally_aliases(self):
        from buffettvalue.debt_review import _net_debt
        values = dict(CashAndCashEquivalentsAtCarryingValue="936000000",
                      DebtLongtermAndShorttermCombinedAmount="23304000000",
                      LongTermDebtCurrent="2959000000", ShortTermBorrowings="2959000000",
                      LongTermDebtNoncurrent="20345000000")
        self.assertEqual(_net_debt(values, "0001571949-26-000015"), 22368000000)
        with self.assertRaises(ValueError):
            _net_debt(values, "0001571949-26-000016")
        with self.assertRaises(ValueError):
            _net_debt(dict(values, ShortTermBorrowings="1"), "0001571949-26-000015")

    def test_reconciled_leases_are_counted_once(self):
        from buffettvalue.debt_review import _net_debt
        values = dict(CashAndCashEquivalentsAtCarryingValue="118300000",
                      DebtCurrent="601400000", DebtLongtermAndShorttermCombinedAmount="2761100000",
                      LongTermDebtAndCapitalLeaseObligations="2159700000",
                      FinanceLeaseLiabilityCurrent="500000", FinanceLeaseLiabilityNoncurrent="1400000",
                      LongTermDebtNoncurrent="2158300000", ShortTermBorrowings="600900000")
        self.assertEqual(_net_debt(values, "0001628280-26-078440"), 2642800000)
        with self.assertRaises(ValueError):
            _net_debt(dict(values, FinanceLeaseLiabilityCurrent="0"), "0001628280-26-078440")
        with self.assertRaises(ValueError):
            _net_debt(dict(values, DebtLongtermAndShorttermCombinedAmount="1"), "0001628280-26-078440")

    def test_verisk_term_loan_and_bond_costs(self):
        from buffettvalue.debt_review import _net_debt
        values = dict(CashAndCashEquivalentsAtCarryingValue="556800000",
                      DebtCurrent="267500000", DebtLongtermAndShorttermCombinedAmount="4495300000",
                      LongTermDebtAndCapitalLeaseObligations="4227800000",
                      FinanceLeaseLiabilityCurrent="18000000", FinanceLeaseLiabilityNoncurrent="20800000")
        self.assertEqual(_net_debt(values, "0001437749-26-035083"), 3938500000)
        with self.assertRaises(ValueError):
            _net_debt(dict(values, FinanceLeaseLiabilityNoncurrent="0"), "0001437749-26-035083")
