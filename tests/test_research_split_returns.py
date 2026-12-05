import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class SplitReturnTests(unittest.TestCase):
    def test_split_adjusts_all_interval_diagnostics(self):
        doc, payload = inputs()
        payload.update(prices=[{'date': day, 'price': price, 'currency': 'USD'}
                               for day, price in [('2026-03-01', 100),
                                                  ('2026-03-02', 55),
                                                  ('2026-03-03', 60)]],
                       share_splits=[{'effective_date': '2026-03-02', 'ratio': 2}],
                       forward_days=2, max_forward_delay_days=0,
                       observed_drawdown=True, annualized_returns=True,
                       cash_distributions=[{'date': '2026-03-02', 'amount': 1, 'currency': 'USD'}],
                       one_way_cost_bps=0,
                       benchmark_prices=[{'date': '2026-03-01', 'price': 100, 'currency': 'USD'},
                                         {'date': '2026-03-03', 'price': 105, 'currency': 'USD'}])
        row = evaluate(doc, payload)['observations'][0]
        self.assertAlmostEqual(row['next_price_return'], .1)
        self.assertAlmostEqual(row['forward_return'], .2)
        self.assertAlmostEqual(row['observed_max_drawdown'], 0)
        self.assertAlmostEqual(row['cash_distribution_return']['cash_per_share_usd'], 2)
        self.assertAlmostEqual(row['cash_distribution_return']['total_return'], .22)
        self.assertAlmostEqual(row['cost_adjusted_return'], .22)
        self.assertAlmostEqual(row['excess_return'], .15)
        self.assertAlmostEqual(row['annualized_return']['annualized_price_return'] / (1.2 ** (365 / 2) - 1), 1)

    def test_reverse_split_and_endpoint_boundaries(self):
        doc, payload = inputs()
        payload.update(prices=[{'date': day, 'price': price, 'currency': 'USD'}
                               for day, price in [('2026-03-01', 10), ('2026-03-02', 40),
                                                  ('2026-03-03', 44)]],
                       share_splits=[{'effective_date': '2026-03-01', 'ratio': 2},
                                     {'effective_date': '2026-03-02', 'ratio': .25}])
        rows = evaluate(doc, payload)['observations']
        self.assertAlmostEqual(rows[0]['next_price_return'], 0)
        self.assertAlmostEqual(rows[1]['next_price_return'], .1)


if __name__ == '__main__':
    unittest.main()
