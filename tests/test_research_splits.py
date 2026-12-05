import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class ShareSplitTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.payload = inputs()
        self.payload['prices'] = [dict(date=d, price=10, currency='USD') for d in
                                  ('2026-03-01', '2026-03-02', '2026-03-03', '2026-03-04')]
        self.payload['dcf_scenarios'] = [dict(name='base', growth=.03, discount=.1,
                                               terminal_growth=.02, years=10)]

    def test_splits_apply_on_effective_day_to_all_valuations(self):
        baseline = evaluate(self.doc, self.payload)['observations']
        rows = evaluate(self.doc, {**self.payload, 'share_splits': [
            {'effective_date': '2026-03-02', 'ratio': 2},
            {'effective_date': '2026-03-04', 'ratio': .25},
            {'effective_date': '2026-03-05', 'ratio': 10}]})['observations']
        for i, factor in enumerate((1, 2, 2, .5)):
            row = rows[i]
            self.assertEqual(row['shares'], baseline[i]['shares'])
            self.assertEqual(row['share_adjustment']['adjusted_shares'], row['shares']['value'] * factor)
            self.assertAlmostEqual(row['dcf']['intrinsic_per_share'], baseline[i]['dcf']['intrinsic_per_share'] / factor)
            self.assertEqual(row['dcf'], row['dcf_scenarios'][0]['dcf'])
        self.assertEqual(len(rows[2]['share_adjustment']['applied_splits']), 1)
        self.assertNotEqual(rows[1]['implied_growth'], baseline[1]['implied_growth'])

    def test_split_at_or_before_share_reference_date_is_not_reapplied(self):
        base = evaluate(self.doc, self.payload)['observations'][0]
        result = evaluate(self.doc, {**self.payload, 'share_splits': [
            {'effective_date': base['shares']['end'], 'ratio': 2}]})['observations'][0]
        self.assertEqual(result['dcf'], base['dcf'])
        self.assertEqual(result['share_adjustment']['applied_splits'], [])

    def test_invalid_split_inputs_and_overflow(self):
        for splits in ('bad', [{'effective_date': '2026-03-02', 'ratio': True}],
                       [{'effective_date': '2026-03-02', 'ratio': 0}],
                       [{'effective_date': '2026-03-02', 'ratio': float('nan')}],
                       [{'effective_date': '2026-03-02', 'ratio': 2}] * 2,
                       [{'effective_date': 'bad', 'ratio': 2}],
                       [{'effective_date': '2026-03-02', 'ratio': 2, 'extra': 1}]):
            with self.subTest(splits=splits), self.assertRaises(ValueError):
                evaluate(self.doc, {**self.payload, 'share_splits': splits})
        rows = evaluate(self.doc, {**self.payload, 'share_splits': [
            {'effective_date': '2026-03-02', 'ratio': 1e308}]})['observations']
        self.assertIsNotNone(rows[0]['dcf'])
        self.assertIsNone(rows[1]['dcf'])
        self.assertIn('ADJUSTED_SHARES_OUT_OF_RANGE', rows[1]['dcf_blockers'])
        self.assertIsNone(rows[1]['screen_selected'])
        self.assertEqual(rows[1]['dcf_scenarios'][0]['status'], 'BLOCKED')


if __name__ == '__main__':
    unittest.main()
