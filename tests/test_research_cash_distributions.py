import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class CashDistributionTests(unittest.TestCase):
    def test_adjacent_and_forward_boundaries_and_screen_independence(self):
        doc, payload = inputs()
        baseline = evaluate(doc, payload)
        dates = [row['date'] for row in payload['prices']]
        distributions = [dict(date=dates[0], amount=99, currency='USD'),
                         dict(date=dates[1], amount=2, currency='USD'),
                         dict(date=dates[2], amount=3, currency='USD')]
        result = evaluate(doc, {**payload, 'cash_distributions': distributions})
        for i, row in enumerate(result['observations'][:2]):
            self.assertEqual(row['cash_distribution_return']['cash_per_share_usd'], i + 2)
            self.assertAlmostEqual(row['cash_distribution_return']['total_return'],
                                   row['next_price_return'] + (i + 2) / row['price_usd'])
            self.assertEqual(row['screen_selected'], baseline['observations'][i]['screen_selected'])
        self.assertIsNone(result['observations'][-1]['cash_distribution_return']['total_return'])
        self.assertEqual(result['screen']['mean_next_price_return'], baseline['screen']['mean_next_price_return'])
        forward = evaluate(doc, {**payload, 'cash_distributions': distributions,
                                 'forward_days': 1, 'max_forward_delay_days': 1000})
        self.assertEqual(forward['observations'][0]['cash_distribution_return']['cash_per_share_usd'], 2)
        self.assertFalse(forward['paper_eligible'])
        self.assertFalse(forward['point_in_time_verified'])

    def test_invalid_inputs_and_empty_series(self):
        doc, payload = inputs()
        for distributions in ([{'date': '2024-01-01', 'amount': -1, 'currency': 'USD'}],
                              [{'date': '2024-01-01', 'amount': True, 'currency': 'USD'}],
                              [{'date': '2024-01-01', 'amount': 1, 'currency': 'EUR'}],
                              [{'date': '2024-01-01', 'amount': float('nan'), 'currency': 'USD'}],
                              [{'date': '2024-01-01', 'amount': 1, 'currency': 'USD'}] * 2):
            with self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'cash_distributions': distributions})
        result = evaluate(doc, {**payload, 'cash_distributions': []})
        self.assertEqual(result['observations'][0]['cash_distribution_return']['total_return'],
                         result['observations'][0]['next_price_return'])


if __name__ == '__main__':
    unittest.main()
