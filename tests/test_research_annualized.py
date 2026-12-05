import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class AnnualizedReturnTests(unittest.TestCase):
    def test_different_holding_periods_and_no_endpoint(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=d, price=p, currency='USD') for d, p in
                             [('2024-01-01', 100), ('2024-07-01', 110),
                              ('2025-07-01', 121)]]
        baseline = evaluate(doc, payload)
        result = evaluate(doc, {**payload, 'annualized_returns': True})
        rows = result['observations']
        self.assertEqual(rows[0]['annualized_return']['holding_days'], 182)
        self.assertAlmostEqual(rows[0]['annualized_return']['annualized_price_return'], 1.1 ** (365 / 182) - 1)
        self.assertAlmostEqual(rows[1]['annualized_return']['annualized_price_return'], .1)
        self.assertEqual(rows[2]['annualized_return']['status'], 'NO_ENDPOINT')
        self.assertEqual([r['screen_selected'] for r in rows],
                         [r['screen_selected'] for r in baseline['observations']])
        self.assertEqual(result['screen']['mean_next_price_return'], baseline['screen']['mean_next_price_return'])
        self.assertFalse(result['paper_eligible'])

    def test_forward_window_and_numeric_overflow(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=d, price=p, currency='USD') for d, p in
                             [('2026-03-01', 1), ('2026-03-02', 100), ('2026-03-03', 100)]]
        result = evaluate(doc, {**payload, 'annualized_returns': True,
                                'forward_days': 1, 'max_forward_delay_days': 0,
                                'evaluation_end': '2026-03-02'})
        self.assertEqual(result['observations'][0]['annualized_return']['status'], 'OUT_OF_RANGE')
        self.assertEqual(result['observations'][1]['annualized_return']['status'], 'NO_ENDPOINT')
        groups = result['screen']['annualized_returns']
        self.assertEqual(sum(groups[g]['out_of_range'] for g in ('selected', 'rejected')), 1)

    def test_optional_and_validation(self):
        doc, payload = inputs()
        result = evaluate(doc, payload)
        self.assertNotIn('annualized_return', result['observations'][0])
        self.assertNotIn('annualized_returns', result['screen'])
        for value in (1, None, 'true'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'annualized_returns': value})


if __name__ == '__main__':
    unittest.main()
