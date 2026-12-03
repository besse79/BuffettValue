import unittest

from buffettvalue.research import quality_score
from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class FcfImprovementTests(unittest.TestCase):
    def test_quality_counts_strict_year_to_year_improvements(self):
        rows = [dict(period_start=f'{year}-01-01', period_end=f'{year}-12-31',
                     free_cash_flow_usd=value)
                for year, value in zip(range(2020, 2025), (-10, 0, 0, -5, 10))]
        quality = quality_score(rows)
        self.assertEqual(quality['resilience']['fcf_improvement_years'], 2)
        self.assertEqual(quality['score'], 2)
        self.assertIsNone(quality_score(rows[:-1])['score'])

    def test_filter_applies_to_scenarios_and_preserves_missing_decisions(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        for row, value in zip(sorted(rows, key=lambda x: x['end']), (100, 120, 120, 110, 150)):
            row['val'] = value
        payload.update(min_quality=0, min_margin=0,
                       dcf_scenarios=[dict(name='base', growth=.03, discount=.1,
                                           terminal_growth=.02, years=10)])
        baseline = evaluate(doc, payload)
        count = baseline['observations'][1]['quality']['resilience']['fcf_improvement_years']
        self.assertEqual(count, 2)
        self.assertTrue(evaluate(doc, {**payload, 'min_fcf_improvement_years': 2})['observations'][1]['screen_selected'])
        result = evaluate(doc, {**payload, 'min_fcf_improvement_years': 3})
        row = result['observations'][1]
        self.assertFalse(row['screen_selected'])
        self.assertFalse(row['dcf_scenarios'][0]['screen_selected'])
        self.assertIn('FCF_IMPROVEMENT_YEARS_BELOW_THRESHOLD', row['screen_reasons'])
        self.assertEqual(result['screen']['min_fcf_improvement_years'], 3)
        self.assertIsNone(result['observations'][0]['screen_selected'])
        self.assertTrue(result['research_only'])
        self.assertFalse(result['paper_eligible'])

    def test_invalid_thresholds(self):
        _, payload = inputs()
        for value in (True, -1, 5, 1.0, '1', float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'min_fcf_improvement_years': value})


if __name__ == '__main__':
    unittest.main()
