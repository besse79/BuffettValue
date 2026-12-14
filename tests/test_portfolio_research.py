from decimal import Decimal as D
from unittest import TestCase
from buffettvalue.portfolio_research import Costs, simulate


class PortfolioTests(TestCase):
    def setUp(self):
        self.days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
        self.prices = {day: {"A": price} for day, price in zip(self.days, [150, 140, 120, 110])}
        self.rates = {day: 1 for day in self.days}
        self.item = dict(intrinsic=220, quality=5, available="2026-01-04", same_filing=True)
        self.values = {self.days[0]: {"A": self.item}}

    def run_window(self, fractional=True, costs=Costs()):
        return simulate(self.days, self.prices, self.rates, self.values,
                        {self.days[2]: {"A": 1}}, fractional=fractional, costs=costs)

    def test_fraction_stop_and_costs(self):
        result = self.run_window()
        self.assertEqual(result["transactions"], 2)
        qty = float(result["history"][0]["quantity"])
        self.assertAlmostEqual(result["equity_eur"], 500-1+qty*(110*.998-140*1.002+1))
        self.assertEqual(result["history"][-1]["reason"], "STOP")
        self.assertEqual(result["history"][-1]["execution"], self.days[-1])
        self.assertEqual(result["average_holding_sessions"], 2)
        self.assertEqual(result["win_rate"], 0)
        self.assertEqual(result["fees_eur"], 1)
        self.assertLessEqual(qty*(140*1.002-126*.998)+1, 10)
        self.assertEqual(self.run_window(False)["transactions"], 0)

    def test_lookahead_and_margin(self):
        self.item["available"] = self.days[0]
        self.assertFalse(self.run_window()["history"])
        self.item["available"] = "2026-01-04"
        self.prices[self.days[1]]["A"] = 170
        self.assertFalse(self.run_window()["history"])
        self.prices[self.days[1]]["A"] = 140
        self.item["same_filing"] = False
        self.assertFalse(self.run_window()["history"])

    def test_ambiguous_calendar_and_costs(self):
        with self.assertRaises(ValueError):
            Costs(proportional=D("-0.01"))
        self.days.reverse()
        with self.assertRaises(ValueError):
            self.run_window()

    def test_position_cap_and_equity_limit(self):
        for key in "BCDEFG":
            self.values[self.days[0]][key] = self.item
            for day in self.days:
                self.prices[day][key] = 150
        result = self.run_window()
        buys = [row for row in result["history"] if row["reason"] == "VALUE"]
        self.assertEqual(len(buys), 5)
        self.assertLessEqual(result["average_exposure"], 1)

    def test_bad_quality_never_supplies_a_buy(self):
        for quality in (None, float("nan"), True, -1, 7):
            self.item["quality"] = quality
            self.assertEqual(self.run_window()["transactions"], 0)

    def test_valuation_day_and_open_position(self):
        self.prices[self.days[2]]["A"] = 150
        self.prices[self.days[3]]["A"] = 221
        output = self.run_window()
        self.assertEqual(output["pending_count"], 1)
        self.assertEqual(output["open_positions"], ["A"])
        self.assertEqual(output["transactions"], 1)
        self.assertIsNone(output["profit_factor"])
        self.assertGreater(output["equity_eur"], 500)
        self.assertFalse(output["paper_eligible"])

    def test_gross_matches_same_fills_and_costs_include_both_sides(self):
        costs = Costs(fixed_eur=D("0.4"), slippage=D(".003"), conversion=D(".002"),
                      proportional=D(".001"))
        result = self.run_window(costs=costs)
        qty = float(result["history"][0]["quantity"])
        self.assertAlmostEqual(result["gross_equity_eur"], 500 + qty*(110-140+1))
        self.assertAlmostEqual(result["total_cost_eur"], .8 + qty*(140+110)*.006)
        self.assertAlmostEqual(result["gross_return"]-result["net_return"],
                               result["total_cost_eur"]/500)
        self.assertEqual(self.run_window(False)["gross_return"], 0)

    def test_unrealized_mark_excludes_unsent_sale_cost(self):
        self.prices[self.days[2]]["A"] = 150
        self.prices[self.days[3]]["A"] = 221
        result = self.run_window()
        qty = float(result["history"][0]["quantity"])
        self.assertAlmostEqual(result["gross_equity_eur"], 500 + qty*(221-140+1))
        self.assertAlmostEqual(result["total_cost_eur"], .5+qty*140*.002)
