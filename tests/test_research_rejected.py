import unittest

from buffettvalue.research import screen_backtest
from test_sec import document, fact


class RejectedCohortTests(unittest.TestCase):
    def test_rejected_returns_and_matched_benchmark_use_same_forward_windows(self):
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31",
                         start=f"{year}-01-01"))
        prices = [dict(date=day, price=price, currency="USD") for day, price in
                  (("2026-03-01", 10000), ("2026-03-11", 11000),
                   ("2026-03-21", 12000), ("2026-03-31", 13000))]
        benchmark = [dict(date=day, price=price, currency="USD") for day, price in
                     (("2026-03-01", 100), ("2026-03-11", 105))]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=5, min_margin=.2, forward_days=10,
                                 max_forward_delay_days=0, benchmark_prices=benchmark)
        self.assertTrue(all(row["screen_selected"] is False for row in result["observations"]))
        rejected = result["screen"]["rejected"]
        self.assertEqual(rejected["intervals"], 3)
        self.assertEqual(rejected["without_return"], 1)
        self.assertEqual(rejected["return_distribution"]["positive"], 3)
        self.assertAlmostEqual(rejected["return_distribution"]["median"], 12000/11000 - 1)
        self.assertAlmostEqual(rejected["mean_return"], (0.1 + 12000/11000 - 1 + 13000/12000 - 1) / 3)
        self.assertEqual(rejected["benchmark"]["matched_intervals"], 1)
        self.assertEqual(rejected["benchmark"]["intervals_without_benchmark"], 2)
        self.assertAlmostEqual(rejected["benchmark"]["mean_excess_return"], .05)
        self.assertFalse(result["paper_eligible"])

    def test_undecidable_is_not_rejected_and_empty_means_are_null(self):
        prices = [dict(date=day, price=10, currency="USD") for day in
                  ("2026-03-01", "2026-03-02")]
        result = screen_backtest({}, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=5, min_margin=.2, benchmark_prices=[])
        rejected = result["screen"]["rejected"]
        self.assertEqual(rejected["intervals"], 0)
        self.assertEqual(rejected["without_return"], 0)
        self.assertIsNone(rejected["mean_return"])
        self.assertIsNone(rejected["benchmark"]["mean_asset_return"])
        self.assertEqual(result["screen"]["coverage"]["undecidable"], 2)


if __name__ == "__main__":
    unittest.main()
