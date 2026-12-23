from decimal import Decimal as D
from unittest import TestCase

from buffettvalue.chronological_comparison import compare, passive, Costs


class MatchedComparator(TestCase):
    def setUp(self):
        self.days = [f"2026-03-0{i}" for i in (2, 3, 4, 5, 6, 9)]
        self.px = dict.fromkeys(self.days, 100)
        self.rates = dict.fromkeys(self.days, 1)
        self.costs = Costs(D("1"), D("0"), D("0"))

    def test_income_starts_after_purchase_and_cash_remains_idle(self):
        r = passive(self.days, self.px, self.rates, dict.fromkeys(self.days, 1),
                    fractional=False, costs=self.costs)
        self.assertEqual((r["units"], r["dividends_eur"], r["total_cost_eur"]), ("4", 16, 1))
        self.assertAlmostEqual(r["net_return"], .03)
        self.assertAlmostEqual(r["max_drawdown"], .002)

    def test_unaffordable_is_not_an_outperformance(self):
        self.px[self.days[1]] = 600
        r = self.run_windows()
        self.assertIsNone(r["windows"][0]["excess"])
        self.assertEqual(r["windows"][0]["spy"]["status"], "UNAFFORDABLE")

    def run_windows(self):
        return compare(self.days, {}, self.rates, {}, {}, self.px, {}, fractional=False,
                       width=3, folds=2, costs=self.costs)

    def test_no_forward_dependency(self):
        r = self.run_windows()
        self.px[self.days[-1]] = 200
        other = self.run_windows()
        self.assertEqual(r["windows"][0], other["windows"][0])
        self.assertNotEqual(r["windows"][1], other["windows"][1])
        self.assertFalse(other["point_in_time_certified"])

    def test_rejects_bad_calendar_and_zero_quote(self):
        self.px[self.days[-1]] = 0
        with self.assertRaises(ValueError):
            self.run_windows()
        self.days.reverse()
        with self.assertRaises(ValueError):
            self.run_windows()
