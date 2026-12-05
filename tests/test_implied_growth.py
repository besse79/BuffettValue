import unittest

from buffettvalue.research import backtest
from buffettvalue.valuation import dcf, implied_growth
from test_sec import document


class ImpliedGrowthTests(unittest.TestCase):
    def test_recovers_model_growth_including_net_cash(self):
        for growth in (-.2, 0, .12, .8):
            with self.subTest(growth=growth):
                price = dcf(100, growth, .1, .02, 10, -50, 100, 1)['intrinsic_per_share']
                result = implied_growth(100, .1, .02, 10, -50, 100, price)
                self.assertEqual(result['status'], 'AVAILABLE')
                self.assertAlmostEqual(result['growth'], growth, places=10)
                self.assertTrue(result['research_only'])

    def test_unavailable_and_bounds(self):
        self.assertEqual(implied_growth(0, .1, .02, 10, 0, 1, 1)['status'], 'NONPOSITIVE_FCF')
        self.assertEqual(implied_growth(-1, .1, .02, 10, 0, 1, 1)['status'], 'NONPOSITIVE_FCF')
        self.assertEqual(implied_growth(100, .1, .02, 10, -1000, 1, 1)['status'], 'BELOW_RANGE')
        self.assertEqual(implied_growth(100, .1, .02, 10, 0, 1, 1e9)['status'], 'ABOVE_RANGE')
        for bounds in ((-1, 1), (0, 0), (False, 1), (0, float('inf'))):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                implied_growth(100, .1, .02, 10, 0, 1, 1, lower=bounds[0], upper=bounds[1])

    def test_backtest_uses_same_filing_and_freshness_guards(self):
        prices = [{'date': day, 'price': 10, 'currency': 'USD'} for day in
                  ('2026-02-15', '2026-03-01', '2028-01-01')]
        rows = backtest(document(), prices, growth=.03, discount=.1,
                        terminal_growth=.02, years=10, net_debt_usd=0)['observations']
        self.assertIsNone(rows[0]['implied_growth'])
        self.assertEqual(rows[1]['implied_growth']['status'], 'AVAILABLE')
        self.assertIsNone(rows[2]['implied_growth'])
        implied = rows[1]['implied_growth']['growth']
        self.assertAlmostEqual(dcf(rows[1]['annual_fcf'][-1]['free_cash_flow_usd'], implied,
                                   .1, .02, 10, 0, rows[1]['shares']['value'], 10)
                               ['intrinsic_per_share'], 10)
