from datetime import date
from unittest import TestCase

from buffettvalue.research_matrix import _calculate
from buffettvalue.sec import summarize
from test_fundamentals import synthetic_companyfacts


class MatrixTests(TestCase):
    def setUp(self):
        self.document = synthetic_companyfacts()
        self.gaap = self.document['facts']['us-gaap']
        self.issuer = dict(facts=dict(observed_at="2025-03-01T10:00:00Z"),
                           timeline={"0000001234-25-000005": dict(day="2025-02-15", form="10-K",
                                                                 accepted="2025-02-15T20:00:00Z")})
        self.row = dict(fcf=summarize(self.document, "2025-03-01")["annual_fcf"][-1], blockers=[])

    def evaluate(self, quarter=False):
        return _calculate(self.document, self.issuer, self.row, date(2025, 3, 5), quarter=quarter)

    def test_missing_capex_does_not_invalidate_independent_indicators(self):
        self.gaap.pop("PaymentsToAcquirePropertyPlantAndEquipment")
        self.row["blockers"].append("FCF_UNRESOLVED")
        result = self.evaluate()
        self.assertAlmostEqual(result["values"]["net_margin"], 82/700)
        self.assertAlmostEqual(result["values"]["cash_conversion"], 180/82)
        self.assertEqual(result["status"]["fcf_margin"], "MISSING_FACT")
        self.assertEqual(result["status"]["revenue_growth"], "OTHER_FILING")

    def test_parent_return_excludes_noncontrolling_equity(self):
        original = self.gaap["StockholdersEquity"]["units"]["USD"]
        self.gaap["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"] = {
            "units": {"USD": [dict(row, val=row["val"] + 200) for row in original]}}
        self.assertAlmostEqual(self.evaluate()["values"]["roe"], 82/405)
        self.gaap.pop("StockholdersEquity")
        self.assertEqual(self.evaluate()["status"]["roe"], "UNRESOLVED_EQUITY")

    def test_current_restatement_unifies_comparison_only_in_same_filing(self):
        rows = self.gaap["RevenueFromContractWithCustomerExcludingAssessedTax"]["units"]["USD"]
        rows.append(dict(rows[-1], start="2023-01-01", end="2023-12-31", val=620))
        self.assertAlmostEqual(self.evaluate()["values"]["revenue_growth"], 700/620 - 1)
        rows.append(dict(rows[-1], val=630))
        self.assertEqual(self.evaluate()["status"]["revenue_growth"], "NO_PRIOR_PERIOD")

    def test_late_acceptance_or_mismatched_filing_cannot_supply_ratios(self):
        filing = next(iter(self.issuer["timeline"].values()))
        for key, wrong in (("accepted", "2025-03-05T00:00:00Z"), ("form", "10-Q"),
                           ("day", "2025-02-16")):
            saved, filing[key] = filing[key], wrong
            result = self.evaluate()
            self.assertFalse(result["values"])
            self.assertEqual(set(result["status"].values()), {"UNVERIFIED_FILING"})
            filing[key] = saved

    def test_incomplete_amendment_never_splices_prior_operating_result(self):
        rows = self.gaap["OperatingIncomeLoss"]["units"]["USD"]
        amendment = "0000001234-25-000006"
        rows.append(dict(rows[-1], filed="2025-02-20", accn=amendment, form="10-K/A", val=130))
        self.issuer["timeline"][amendment] = dict(day="2025-02-20", form="10-K/A",
                                                 accepted="2025-02-20T13:00:00Z")
        self.assertNotIn("operating_margin", self.evaluate()["values"])
        self.assertFalse(self.evaluate()["values"])

    def test_quarter_never_inferred_from_ytd_or_another_currency(self):
        filing = next(iter(self.issuer["timeline"].values()))
        filing["form"] = "10-Q"
        for name in ("OperatingIncomeLoss", "RevenueFromContractWithCustomerExcludingAssessedTax",
                     "NetIncomeLoss"):
            units = self.gaap[name]["units"]
            units["USD"][-1]["form"] = "10-Q"
            units["USD"][-1]["start"] = "2024-10-01"
        self.assertAlmostEqual(self.evaluate(True)["values"]["net_margin"], 82/700)
        units["EUR"] = units.pop("USD")
        self.assertNotIn("net_margin", self.evaluate(True)["values"])

    def test_conflicting_currency_and_missing_start_on_new_revision(self):
        units = self.gaap["OperatingIncomeLoss"]["units"]
        units["EUR"] = [dict(units["USD"][-1], filed="2025-02-20")]
        self.assertEqual(self.evaluate()["status"]["operating_margin"], "INVALID_PERIOD_OR_UNIT")
        bad = units.pop("EUR")[0]
        bad.pop("start")
        units["USD"].append(bad)
        self.assertFalse(self.evaluate()["values"])

    def test_ytd_excluded_even_if_other_quarterly_inputs_are_usable(self):
        filing = next(iter(self.issuer["timeline"].values()))
        filing["form"] = "10-Q"
        for name in ("OperatingIncomeLoss", "RevenueFromContractWithCustomerExcludingAssessedTax",
                     "NetIncomeLoss"):
            item = self.gaap[name]["units"]["USD"][-1]
            item.update(form="10-Q", start="2024-10-01")
        item["start"] = "2024-01-01"
        self.assertEqual(self.evaluate(True)["status"]["net_margin"], "MISSING_FACT")

    def add_flow(self, tag, value, **extra):
        template = self.gaap["OperatingIncomeLoss"]["units"]["USD"][-1]
        row = dict(template, val=value, **extra)
        self.gaap.setdefault(tag, {"units": {"USD": []}})["units"]["USD"].append(row)
        return row

    def test_exact_consolidated_revenue_requires_profit_bridge(self):
        self.add_flow("Revenues", 800)
        self.assertEqual(self.evaluate()["status"]["net_margin"], "CONFLICT")
        self.add_flow("CostsAndExpenses", 680)
        result = self.evaluate()
        self.assertEqual(result["values"]["net_margin"], 82/800)
        self.assertEqual(result["values"]["operating_margin"], 120/800)
        self.assertEqual(result["values"]["fcf_margin"], 152/800)
        self.assertEqual(result["reconciliations"][0]["metric"], "revenue")
        self.add_flow("GrossProfit", 400)
        self.add_flow("CostOfRevenue", 399.999)
        self.assertEqual(self.evaluate()["status"]["net_margin"], "CONFLICT")

    def test_same_day_disagreement_or_currency_blocks_reconciliation(self):
        self.add_flow("Revenues", 800)
        self.add_flow("CostsAndExpenses", 680)
        units = self.gaap["CostsAndExpenses"]["units"]
        units["EUR"] = list(units["USD"])
        self.assertEqual(self.evaluate()["status"]["net_margin"], "CONFLICT")
        units.pop("EUR")
        self.add_flow("Revenues", 800, accn="0000001234-25-000003")
        self.assertEqual(self.evaluate()["status"]["net_margin"], "CONFLICT")

    def test_profit_net_of_minority_requires_exact_independent_common_result(self):
        self.gaap.pop("NetIncomeLoss")
        self.add_flow("ProfitLoss", 100)
        self.add_flow("NetIncomeLossAttributableToNoncontrollingInterest", 18)
        self.assertNotIn("roe", self.evaluate()["values"])
        common = self.add_flow("NetIncomeLossAvailableToCommonStockholdersBasic", 82)
        result = self.evaluate()
        self.assertEqual(result["values"]["roe"], 82/405)
        self.assertEqual(result["values"]["cash_conversion"], 180/82)
        common["val"] = 81
        self.assertNotIn("roe", self.evaluate()["values"])
        common.update(val=82, start="2024-02-01")
        self.assertNotIn("roe", self.evaluate()["values"])

    def test_prior_revenue_reconciled_only_on_the_same_annual_filing(self):
        prior = dict(start="2023-01-01", end="2023-12-31")
        self.add_flow("Revenues", 680, **prior)
        self.add_flow("RevenueFromContractWithCustomerExcludingAssessedTax", 610, **prior)
        self.add_flow("GrossProfit", 180, **prior)
        cost = self.add_flow("CostOfRevenue", 500, **prior)
        self.assertNotIn("revenue_growth", self.evaluate()["values"])
        self.add_flow("Revenues", 700)
        self.assertEqual(self.evaluate()["values"]["revenue_growth"], 700/680-1)
        cost["accn"] = "0000001234-25-000003"
        self.assertNotIn("revenue_growth", self.evaluate()["values"])
