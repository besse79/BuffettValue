import unittest

from buffettvalue.research import screen_backtest
from test_sec import document, fact


class CohortTests(unittest.TestCase):
    def test_decision_year_and_missing_forward_returns(self):
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31",
                         start=f"{year}-01-01"))
        prices = [dict(date=day, price=price, currency="USD") for day, price in
                  (("2025-12-30", 1), ("2026-12-30", 1),
                   ("2027-01-01", 2), ("2027-01-03", 1))]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=0, min_margin=0, forward_days=2,
                                 max_forward_delay_days=0, max_fcf_age_days=2000,
                                 max_shares_age_days=2000)
        cohorts = result["screen"]["calendar_year_cohorts"]
        self.assertEqual([x["year"] for x in cohorts], [2025, 2026, 2027])
        self.assertEqual(cohorts[0]["undecidable"], 1)
        self.assertEqual(cohorts[1]["selected"]["mean_return"], 1)
        self.assertEqual(cohorts[1]["selected"]["return_distribution"]["intervals"], 1)
        self.assertEqual(cohorts[2]["selected"]["observations"], 2)
        self.assertEqual(cohorts[2]["selected"]["without_return"], 1)
        self.assertEqual(cohorts[2]["selected"]["mean_return"], -.5)
        self.assertFalse(result["paper_eligible"])

    def test_rejected_and_window_boundaries(self):
        prices = [dict(date=day, price=1, currency="USD") for day in
                  ("2025-12-31", "2026-01-01", "2026-01-02")]
        result = screen_backtest({}, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=0, min_margin=0, evaluation_start="2026-01-01")
        cohort, = result["screen"]["calendar_year_cohorts"]
        self.assertEqual(cohort["year"], 2026)
        self.assertEqual(cohort["undecidable"], 2)
        self.assertEqual(cohort["rejected"]["observations"], 0)
        self.assertIsNone(cohort["rejected"]["mean_return"])

    def test_rejected_returns_are_counted_separately(self):
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31",
                         start=f"{year}-01-01"))
        prices = [dict(date=day, price=price, currency="USD") for day, price in
                  (("2026-03-01", 1000), ("2026-03-02", 1100))]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=0, min_margin=0)
        cohort, = result["screen"]["calendar_year_cohorts"]
        self.assertEqual(cohort["rejected"]["observations"], 2)
        self.assertEqual(cohort["rejected"]["without_return"], 1)
        self.assertAlmostEqual(cohort["rejected"]["mean_return"], .1)
        self.assertEqual(cohort["selected"]["observations"], 0)


if __name__ == "__main__":
    unittest.main()
