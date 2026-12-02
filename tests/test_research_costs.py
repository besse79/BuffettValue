import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class CostSensitivityTests(unittest.TestCase):
    def test_costs_and_distributions_leave_screen_unchanged(self):
        doc, payload = inputs()
        baseline = evaluate(doc, payload)
        dates = [row['date'] for row in payload['prices']]
        result = evaluate(doc, {**payload, 'one_way_cost_bps': 100,
                                'cash_distributions': [{'date': dates[1], 'amount': 2, 'currency': 'USD'}]})
        for original, row in zip(baseline['observations'], result['observations']):
            self.assertEqual(original['screen_selected'], row['screen_selected'])
            if row['next_price_return'] is None:
                self.assertIsNone(row['cost_adjusted_return'])
            else:
                cash = row['cash_distribution_return']['cash_per_share_usd']
                expected = ((1 + row['next_price_return']) * .99 + cash / row['price_usd']) / 1.01 - 1
                self.assertAlmostEqual(row['cost_adjusted_return'], expected)
        self.assertEqual(baseline['screen']['mean_next_price_return'], result['screen']['mean_next_price_return'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_forward_window_empty_groups_and_zero_cost(self):
        doc, payload = inputs()
        result = evaluate(doc, {**payload, 'one_way_cost_bps': 0, 'forward_days': 1,
                                'max_forward_delay_days': 0})
        for row in result['observations']:
            self.assertEqual(row['cost_adjusted_return'], row['forward_return'])
        summary = result['screen']['cost_sensitivity']
        self.assertFalse(summary['includes_cash_distributions'])
        self.assertEqual(summary['selected']['intervals'], 0)
        self.assertIsNone(summary['selected']['mean_return'])

    def test_selected_and_rejected_summaries(self):
        doc, payload = inputs()
        selected = evaluate(doc, {**payload, 'one_way_cost_bps': 50})
        summary = selected['screen']['cost_sensitivity']
        self.assertEqual(summary['selected']['intervals'], 1)
        self.assertAlmostEqual(summary['selected']['mean_return'],
                               selected['observations'][1]['cost_adjusted_return'])
        rejected = evaluate(doc, {**payload, 'min_quality': 6, 'one_way_cost_bps': 50})
        summary = rejected['screen']['cost_sensitivity']
        self.assertEqual(summary['rejected']['intervals'], 1)
        self.assertAlmostEqual(summary['rejected']['mean_return'],
                               rejected['observations'][1]['cost_adjusted_return'])

    def test_invalid_costs_and_default_compatibility(self):
        doc, payload = inputs()
        baseline = evaluate(doc, payload)
        self.assertNotIn('cost_sensitivity', baseline['screen'])
        for value in (True, -1, 10000, float('nan'), float('inf'), '1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'one_way_cost_bps': value})


if __name__ == '__main__':
    unittest.main()
