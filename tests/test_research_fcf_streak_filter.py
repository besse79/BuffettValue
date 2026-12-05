import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class FcfStreakFilterTests(unittest.TestCase):
    def test_limit_applies_to_base_and_scenarios_with_inclusive_boundary(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        for row in rows:
            if row['end'] in ('2022-12-31', '2023-12-31'):
                row['val'] = 10
        payload.update(min_quality=0, dcf_scenarios=[dict(
            name='base', growth=.03, discount=.1, terminal_growth=.02, years=10)])
        baseline = evaluate(doc, payload)
        self.assertTrue(baseline['observations'][1]['screen_selected'])
        self.assertEqual(baseline['observations'][1]['quality']['resilience']['longest_nonpositive_streak'], 2)
        accepted = evaluate(doc, {**payload, 'max_nonpositive_fcf_streak': 2})
        self.assertTrue(accepted['observations'][1]['screen_selected'])
        self.assertTrue(accepted['observations'][1]['dcf_scenarios'][0]['screen_selected'])
        rejected = evaluate(doc, {**payload, 'max_nonpositive_fcf_streak': 1})
        row = rejected['observations'][1]
        self.assertFalse(row['screen_selected'])
        self.assertFalse(row['dcf_scenarios'][0]['screen_selected'])
        self.assertIn('FCF_NONPOSITIVE_STREAK_ABOVE_THRESHOLD', row['screen_reasons'])
        self.assertEqual(rejected['screen']['max_nonpositive_fcf_streak'], 1)
        self.assertIsNone(rejected['observations'][0]['screen_selected'])
        self.assertFalse(rejected['paper_eligible'])
        self.assertFalse(rejected['point_in_time_verified'])

    def test_invalid_limits_rejected_even_without_fundamentals(self):
        _, payload = inputs()
        for value in (True, -1, 6, 1.0, '1', float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'max_nonpositive_fcf_streak': value})


if __name__ == '__main__':
    unittest.main()
