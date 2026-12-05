import unittest

from buffettvalue.research import quality_score
from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class FcfDeclineTests(unittest.TestCase):
    def test_strict_declines_and_equal_values_break_streak(self):
        rows = [dict(period_start=f'{year}-01-01', period_end=f'{year}-12-31',
                     free_cash_flow_usd=value)
                for year, value in zip(range(2020, 2025), (10, 8, 8, 7, 6))]
        quality = quality_score(rows)
        self.assertEqual(quality['resilience']['longest_fcf_decline_streak'], 2)
        self.assertEqual(quality['score'], 5)
        for row, value in zip(rows, (5, 4, 3, 2, 1)):
            row['free_cash_flow_usd'] = value
        self.assertEqual(quality_score(rows)['resilience']['longest_fcf_decline_streak'], 4)
        self.assertIsNone(quality_score(rows[:-1])['score'])

    def test_filter_applies_to_scenarios_without_changing_score(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        for row, value in zip(sorted(rows, key=lambda x: x['end']), (150, 140, 130, 130, 120)):
            row['val'] = value
        payload.update(min_quality=0, min_margin=0,
                       dcf_scenarios=[dict(name='base', growth=.03, discount=.1,
                                           terminal_growth=.02, years=10)])
        baseline = evaluate(doc, payload)['observations'][1]
        self.assertTrue(baseline['screen_selected'])
        self.assertEqual(baseline['quality']['resilience']['longest_fcf_decline_streak'], 2)
        accepted = evaluate(doc, {**payload, 'max_fcf_decline_streak': 2})
        self.assertTrue(accepted['observations'][1]['screen_selected'])
        result = evaluate(doc, {**payload, 'max_fcf_decline_streak': 1})
        row = result['observations'][1]
        self.assertFalse(row['screen_selected'])
        self.assertFalse(row['dcf_scenarios'][0]['screen_selected'])
        self.assertEqual(row['quality']['score'], baseline['quality']['score'])
        self.assertIn('FCF_DECLINE_STREAK_ABOVE_THRESHOLD', row['screen_reasons'])
        self.assertEqual(result['screen']['max_fcf_decline_streak'], 1)
        self.assertIsNone(result['observations'][0]['screen_selected'])
        self.assertTrue(result['research_only'])
        self.assertFalse(result['paper_eligible'])

    def test_invalid_thresholds(self):
        _, payload = inputs()
        for value in (True, -1, 5, 1.0, '1', float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'max_fcf_decline_streak': value})


if __name__ == '__main__':
    unittest.main()
