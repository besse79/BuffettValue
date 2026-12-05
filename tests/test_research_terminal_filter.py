import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class TerminalFilterTests(unittest.TestCase):
    def test_limit_is_inclusive_and_applies_to_scenarios(self):
        doc, payload = inputs()
        scenario = dict(name='short', growth=.03, discount=.1, terminal_growth=.02, years=2)
        baseline = evaluate(doc, {**payload, 'dcf_scenarios': [scenario]})
        row = baseline['observations'][1]
        limit = row['dcf']['terminal_share_of_enterprise_value']
        result = evaluate(doc, {**payload, 'dcf_scenarios': [scenario], 'max_terminal_share': limit})
        row = result['observations'][1]
        self.assertTrue(row['screen_selected'])
        self.assertFalse(row['dcf_scenarios'][0]['screen_selected'])
        self.assertEqual(result['screen']['max_terminal_share'], limit)
        strict = evaluate(doc, {**payload, 'max_terminal_share': 0})
        self.assertFalse(strict['observations'][1]['screen_selected'])
        self.assertIn('TERMINAL_SHARE_ABOVE_THRESHOLD', strict['observations'][1]['screen_reasons'])
        self.assertIsNone(strict['observations'][0]['screen_selected'])
        self.assertFalse(strict['paper_eligible'])
        self.assertFalse(strict['point_in_time_verified'])

    def test_invalid_limits_are_rejected_even_without_fundamentals(self):
        _, payload = inputs()
        for value in (True, -0.01, 1.01, float('nan'), float('inf'), '0.5'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'max_terminal_share': value})

    def test_omitting_limit_preserves_decisions(self):
        doc, payload = inputs()
        result = evaluate(doc, payload)
        unlimited = evaluate(doc, {**payload, 'max_terminal_share': 1})
        self.assertEqual([r['screen_selected'] for r in result['observations']],
                         [r['screen_selected'] for r in unlimited['observations']])
        self.assertNotIn('max_terminal_share', result['screen'])


if __name__ == '__main__':
    unittest.main()
