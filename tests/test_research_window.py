import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class EvaluationWindowTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.payload = inputs()
        self.payload['prices'] = [dict(date=day, price=price, currency='USD') for day, price in [
            ('2026-03-01', 10), ('2026-03-02', 11), ('2026-03-03', 12), ('2026-03-04', 100)]]

    def test_inclusive_window_excludes_future_return_and_benchmark_endpoint(self):
        self.payload.update(evaluation_start='2026-03-02', evaluation_end='2026-03-03',
                            benchmark_prices=self.payload['prices'])
        result = evaluate(self.doc, self.payload)
        rows = result['observations']
        self.assertEqual([r['date'] for r in rows], ['2026-03-02', '2026-03-03'])
        self.assertEqual(result['evaluation_window'], {'start': '2026-03-02', 'end': '2026-03-03'})
        self.assertIsNone(rows[-1]['next_price_return'])
        self.assertIsNone(rows[-1]['benchmark_return'])
        self.assertEqual(result['screen']['coverage']['observations'], 2)
        self.assertFalse(result['paper_eligible'])

    def test_forward_horizon_cannot_use_price_after_window(self):
        self.payload.update(evaluation_end='2026-03-03', forward_days=2, max_forward_delay_days=0)
        rows = evaluate(self.doc, self.payload)['observations']
        self.assertEqual(rows[0]['forward_date'], '2026-03-03')
        self.assertIsNone(rows[1]['forward_date'])
        self.assertIsNone(rows[1]['forward_return'])

    def test_invalid_window_and_outside_input_are_rejected(self):
        for start, end in [('2026-03-04', '2026-03-01'), ('bad', None), ('2026-03-04', None)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                evaluate(self.doc, dict(self.payload, evaluation_start=start, evaluation_end=end))
        self.payload['prices'][0]['currency'] = 'EUR'
        with self.assertRaises(ValueError):
            evaluate(self.doc, dict(self.payload, evaluation_start='2026-03-02'))

    def test_omitting_window_preserves_results(self):
        baseline = evaluate(self.doc, self.payload)
        result = evaluate(self.doc, dict(self.payload, evaluation_start=None, evaluation_end=None))
        self.assertEqual(result, baseline)


if __name__ == '__main__':
    unittest.main()
