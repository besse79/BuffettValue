import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class PositiveFcfFilterTests(unittest.TestCase):
    def test_persistence_is_independent_of_growth_point_and_applies_to_scenarios(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        for row in rows:
            if row['end'] in ('2022-12-31', '2024-12-31'):
                row['val'] = 10
        payload.update(min_quality=0, dcf_scenarios=[dict(
            name='base', growth=.03, discount=.1, terminal_growth=.02, years=10)])
        baseline = evaluate(doc, payload)
        row = baseline['observations'][1]
        self.assertTrue(row['screen_selected'])
        count = row['quality']['positive_fcf_years']
        self.assertEqual(count, 3)
        accepted = evaluate(doc, {**payload, 'min_positive_fcf_years': count})
        self.assertTrue(accepted['observations'][1]['screen_selected'])
        rejected = evaluate(doc, {**payload, 'min_positive_fcf_years': count + 1})
        row = rejected['observations'][1]
        self.assertFalse(row['screen_selected'])
        self.assertFalse(row['dcf_scenarios'][0]['screen_selected'])
        self.assertIn('FCF_POSITIVE_YEARS_BELOW_THRESHOLD', row['screen_reasons'])
        self.assertEqual(rejected['screen']['min_positive_fcf_years'], 4)
        self.assertIsNone(rejected['observations'][0]['screen_selected'])
        self.assertTrue(rejected['research_only'])
        self.assertFalse(rejected['paper_eligible'])

    def test_invalid_thresholds_rejected_without_fundamentals(self):
        _, payload = inputs()
        for value in (True, -1, 6, 1.0, '1', float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'min_positive_fcf_years': value})


if __name__ == '__main__':
    unittest.main()
