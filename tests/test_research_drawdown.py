import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class ObservedDrawdownTests(unittest.TestCase):
    def test_forward_path_and_decisions(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=f'2026-03-0{i + 1}', price=p, currency='USD')
                             for i, p in enumerate([100, 120, 90, 110, 130])]
        options = dict(forward_days=3, max_forward_delay_days=0)
        baseline = evaluate(doc, {**payload, **options})
        result = evaluate(doc, {**payload, **options, 'observed_drawdown': True})
        rows = result['observations']
        self.assertAlmostEqual(rows[0]['observed_max_drawdown'], -.25)
        self.assertAlmostEqual(rows[1]['observed_max_drawdown'], -.25)
        self.assertIsNone(rows[2]['observed_max_drawdown'])
        self.assertEqual([r['screen_selected'] for r in rows],
                         [r['screen_selected'] for r in baseline['observations']])
        self.assertEqual(result['screen']['mean_forward_return'], baseline['screen']['mean_forward_return'])
        self.assertEqual(sum(result['screen']['observed_drawdown'][group]['intervals']
                             for group in ('selected', 'rejected')), 2)
        self.assertFalse(result['paper_eligible'])

    def test_window_and_missing_endpoint(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=f'2026-03-0{i + 1}', price=p, currency='USD')
                             for i, p in enumerate([10, 5, 15, 2])]
        result = evaluate(doc, {**payload, 'observed_drawdown': True,
                                'forward_days': 2, 'max_forward_delay_days': 0,
                                'evaluation_end': '2026-03-03'})
        self.assertEqual(result['observations'][0]['observed_max_drawdown'], -.5)
        self.assertIsNone(result['observations'][1]['observed_max_drawdown'])
        self.assertEqual(len(result['observations']), 3)

    def test_default_and_validation(self):
        doc, payload = inputs()
        result = evaluate(doc, payload)
        self.assertNotIn('observed_max_drawdown', result['observations'][0])
        self.assertNotIn('observed_drawdown', result['screen'])
        for value in (1, None, 'true'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'observed_drawdown': value})


if __name__ == '__main__':
    unittest.main()
