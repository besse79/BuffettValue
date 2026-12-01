import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.valuation import dcf
from test_research_cli import inputs


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.payload = inputs()
        self.scenarios = [
            dict(name='cautious', growth=0, discount=.12, terminal_growth=.01, years=10),
            dict(name='optimistic', growth=.08, discount=.09, terminal_growth=.02, years=10),
        ]

    def test_scenarios_use_same_point_in_time_inputs_without_changing_screen(self):
        baseline = evaluate(self.doc, self.payload)
        result = evaluate(self.doc, {**self.payload, 'dcf_scenarios': self.scenarios})
        self.assertEqual(result['screen'], baseline['screen'])
        for original, row in zip(baseline['observations'], result['observations']):
            self.assertEqual(row['screen_selected'], original['screen_selected'])
            self.assertEqual(row['dcf'], original['dcf'])
            self.assertEqual([s['name'] for s in row['dcf_scenarios']], ['cautious', 'optimistic'])
            if row['dcf'] is None:
                self.assertTrue(all(s['dcf'] is None for s in row['dcf_scenarios']))
            else:
                self.assertEqual(len(row['dcf']['projections']), self.payload['years'])
                self.assertAlmostEqual(row['dcf']['equity_value'] / row['shares']['value'],
                                       row['dcf']['intrinsic_per_share'])
                for scenario in row['dcf_scenarios']:
                    self.assertEqual(len(scenario['dcf']['projections']), scenario['years'])
                    expected = dcf(row['annual_fcf'][-1]['free_cash_flow_usd'],
                                   scenario['growth'], scenario['discount'],
                                   scenario['terminal_growth'], scenario['years'], 0,
                                   row['shares']['value'], row['price_usd'])
                    self.assertEqual(scenario['dcf'], expected)
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_stale_inputs_and_missing_dated_assumptions_block_scenarios(self):
        for extra in ({'max_fcf_age_days': 0}, {'assumptions_history': []},
                      {'net_debt_history': []}):
            result = evaluate(self.doc, {**self.payload, **extra, 'dcf_scenarios': self.scenarios})
            self.assertTrue(all(s['dcf'] is None for row in result['observations']
                                for s in row['dcf_scenarios']))

    def test_validate_even_when_no_fundamentals(self):
        for invalid in ([], self.scenarios * 11, [self.scenarios[0]] * 2,
                        [dict(self.scenarios[0], name=' ')],
                        [dict(self.scenarios[0], discount=.01)],
                        [dict(self.scenarios[0], growth='bad')],
                        [dict(self.scenarios[0], extra=1)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                evaluate({}, {**self.payload, 'dcf_scenarios': invalid})


if __name__ == '__main__':
    unittest.main()
