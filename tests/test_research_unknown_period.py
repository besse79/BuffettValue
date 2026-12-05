import unittest

from buffettvalue.research import screen_backtest
from test_sec import document, fact


class UnknownAnnualPeriodTests(unittest.TestCase):
    def test_unknown_start_and_later_competing_period_block_historical_year(self):
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        rows = doc["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        bad = fact(100, "2026-04-01", end="2023-12-30", start="2023-01-01")
        del bad["start"]
        rows.append(bad)
        # A later valid annual fact for the same end resolves the malformed one.
        rows.append(fact(100, "2026-06-01", end="2023-12-30", start="2023-01-01"))
        prices = [{"date": day, "price": 10, "currency": "USD"} for day in
                  ("2026-04-01", "2026-04-02", "2026-06-02")]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=5, min_margin=.2, fcf_basis="five_year_average")
        before, blocked, corrected = result["observations"]
        self.assertTrue(before["screen_selected"])
        self.assertIsNone(blocked["quality"]["score"])
        self.assertIsNone(blocked["dcf"])
        self.assertIsNone(blocked["screen_selected"])
        # The correction reveals a competing overlapping annual period, so it
        # remains excluded rather than choosing an arbitrary fiscal year.
        self.assertIsNone(corrected["quality"]["score"])
        self.assertIsNone(corrected["dcf"])
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["point_in_time_verified"])


if __name__ == "__main__":
    unittest.main()
