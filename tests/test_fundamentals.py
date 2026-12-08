"""Synthetic-only SEC Company Facts tests; fixture values are not runtime data."""
import unittest

from buffettvalue.fundamentals import fundamental_quality


def synthetic_companyfacts():
    tags = {
        "NetCashProvidedByUsedInOperatingActivities": [],
        "PaymentsToAcquirePropertyPlantAndEquipment": [],
        "OperatingIncomeLoss": [],
        "RevenueFromContractWithCustomerExcludingAssessedTax": [],
        "NetIncomeLoss": [],
        "StockholdersEquity": [],
    }
    for index, year in enumerate(range(2020, 2025)):
        start, end = f"{year}-01-01", f"{year}-12-31"
        filed, accession = f"{year + 1}-02-15", f"0000001234-{year + 1 - 2000:02d}-{index + 1:06d}"
        values = {
            "NetCashProvidedByUsedInOperatingActivities": 100 + 20 * index,
            "PaymentsToAcquirePropertyPlantAndEquipment": 20 + 2 * index,
            "OperatingIncomeLoss": 80 + 10 * index,
            "RevenueFromContractWithCustomerExcludingAssessedTax": 500 + 50 * index,
            "NetIncomeLoss": 50 + 8 * index,
        }
        for tag, value in values.items():
            tags[tag].append({"start": start, "end": end, "filed": filed,
                              "form": "10-K", "accn": accession, "val": value})
        equity_units = tags["StockholdersEquity"]
        equity_units.append({"end": end, "filed": filed, "form": "10-K",
                             "accn": accession, "val": 300 + 30 * index})
        if index:
            equity_units.append({"end": f"{year - 1}-12-31", "filed": filed,
                                 "form": "10-K", "accn": accession,
                                 "val": 300 + 30 * (index - 1)})
    return {"cik": 1234567, "entityName": "SYNTHETIC TEST ENTITY",
            "facts": {"us-gaap": {tag: {"units": {"USD": rows}}
                                  for tag, rows in tags.items()}, "dei": {}}}


class FundamentalQualityTests(unittest.TestCase):
    def test_quality_ratios_are_same_filing_and_point_in_time(self):
        result = fundamental_quality(synthetic_companyfacts(), "2026-01-01")
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["latest"]["accession"], "0000001234-25-000005")
        self.assertAlmostEqual(result["latest"]["operating_margin"], 120 / 700)
        self.assertAlmostEqual(result["latest"]["net_margin"], 82 / 700)
        self.assertIsNotNone(result["latest"]["roe"])
        self.assertTrue(result["latest"]["provenance_complete"])
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["signal_generated"])

    def test_cutoff_excludes_later_filing(self):
        result = fundamental_quality(synthetic_companyfacts(), "2025-02-01")
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["latest"]["period_end"], "2023-12-31")
        self.assertLessEqual(result["latest"]["filed"], result["as_of"])

    def test_missing_accession_does_not_fall_back_to_older_year(self):
        document = synthetic_companyfacts()
        rows = document["facts"]["us-gaap"]["OperatingIncomeLoss"]["units"]["USD"]
        rows[-1].pop("accn")
        result = fundamental_quality(document, "2026-01-01")
        self.assertEqual(result["status"], "UNRESOLVED")
        self.assertIsNone(result["latest"])
        self.assertEqual(result["newest_input_period_end"], "2024-12-31")
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["signal_generated"])


if __name__ == "__main__":
    unittest.main()
