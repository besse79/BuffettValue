import unittest

from buffettvalue.research import screen_backtest
from test_sec import document, fact


class ReturnDistributionTests(unittest.TestCase):
    def test_selected_forward_outcomes_and_non_overlapping_sample(self):
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31",
                         start=f"{year}-01-01"))
        prices = [dict(date=f"2026-03-{day:02d}", price=price, currency="USD")
                  for day, price in ((1, 1), (2, 2), (3, 1), (4, 1), (5, 2))]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=0, min_margin=0, forward_days=2,
                                 max_forward_delay_days=0,
                                 dcf_scenarios=[dict(name="base", growth=.03, discount=.1,
                                                     terminal_growth=.02, years=10)])
        distribution = result["screen"]["return_distribution"]
        self.assertEqual(distribution, dict(intervals=3, minimum=-.5, median=0.0,
                                            maximum=1.0, negative=1, zero=1, positive=1))
        self.assertEqual(result["scenario_screens"][0]["return_distribution"], distribution)
        non_overlap = result["screen"]["non_overlapping"]["return_distribution"]
        self.assertEqual(non_overlap["intervals"], 2)
        self.assertEqual(non_overlap["median"], .5)
        self.assertEqual(result["screen"]["coverage"]["selected_without_return"], 2)
        self.assertFalse(result["paper_eligible"])

    def test_undecidable_observations_do_not_enter_distributions(self):
        prices = [dict(date=day, price=1, currency="USD") for day in
                  ("2026-03-01", "2026-03-02")]
        result = screen_backtest({}, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=0, min_margin=0)
        for distribution in (result["screen"]["return_distribution"],
                             result["screen"]["rejected"]["return_distribution"]):
            self.assertEqual(distribution["intervals"], 0)
            self.assertIsNone(distribution["median"])
            self.assertIsNone(distribution["minimum"])


if __name__ == "__main__":
    unittest.main()
