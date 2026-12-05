import unittest

from buffettvalue.research import screen_backtest
from test_sec import document, fact


class BenchmarkDistributionTests(unittest.TestCase):
    def setUp(self):
        self.doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                self.doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31",
                         start=f"{year}-01-01"))

    def run_screen(self, multiplier, benchmark, **options):
        prices = [dict(date=f"2026-03-{day:02d}", price=value * multiplier, currency="USD")
                  for day, value in ((1, 1), (2, 2), (3, 1), (4, 2), (5, 1))]
        return screen_backtest(self.doc, prices, growth=.03, discount=.1,
                               terminal_growth=.02, years=10, net_debt_usd=0,
                               min_quality=0, min_margin=0, benchmark_prices=benchmark,
                               **options)

    def test_selected_matched_distributions_and_non_overlapping_windows(self):
        benchmark = [dict(date=f"2026-03-{day:02d}", price=value, currency="USD")
                     for day, value in ((1, 1), (2, 1), (3, 1), (4, 1))]
        result = self.run_screen(1, benchmark, forward_days=2, max_forward_delay_days=0)
        paired = result["screen"]["benchmark"]
        self.assertEqual(paired["matched_selected_intervals"], 2)
        self.assertEqual(paired["selected_intervals_without_benchmark"], 1)
        self.assertEqual(paired["excess_return_distribution"]["zero"], 2)
        self.assertEqual(paired["asset_return_distribution"]["intervals"], 2)
        nonoverlap = result["screen"]["non_overlapping"]["benchmark"]
        self.assertEqual(nonoverlap["matched_selected_intervals"], 1)
        self.assertEqual(nonoverlap["selected_intervals_without_benchmark"], 1)
        self.assertEqual(nonoverlap["excess_return_distribution"]["intervals"], 1)
        self.assertFalse(result["paper_eligible"])

    def test_rejected_pairing_and_empty_coverage(self):
        benchmark = [dict(date=f"2026-03-{day:02d}", price=value, currency="USD")
                     for day, value in ((1, 1), (2, 1), (3, 1))]
        result = self.run_screen(10000, benchmark)
        paired = result["screen"]["rejected"]["benchmark"]
        self.assertEqual(paired["matched_intervals"], 2)
        self.assertEqual(paired["intervals_without_benchmark"], 2)
        excess = paired["excess_return_distribution"]
        self.assertEqual((excess["positive"], excess["negative"], excess["zero"]), (1, 1, 0))
        self.assertAlmostEqual(excess["median"], .25)
        empty = self.run_screen(10000, [])["screen"]["rejected"]["benchmark"]
        self.assertEqual(empty["excess_return_distribution"]["intervals"], 0)
        self.assertIsNone(empty["excess_return_distribution"]["median"])


if __name__ == "__main__":
    unittest.main()
