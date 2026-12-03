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
            for row in result['observations']:
                summary = row['dcf_scenario_range']
                self.assertEqual((summary['available'], summary['blocked'], summary['out_of_range']), (0, 2, 0))
                self.assertIsNone(summary['minimum_per_share'])
                self.assertEqual(summary['maximum_scenarios'], [])

    def test_scenario_range_tracks_ties_and_excludes_numeric_failures(self):
        scenarios = [self.scenarios[0], dict(self.scenarios[0], name='same'),
                     dict(name='extreme', growth=10 ** 30.7, discount=.1,
                          terminal_growth=.02, years=10)]
        result = evaluate(self.doc, {**self.payload, 'dcf_scenarios': scenarios})
        row = result['observations'][1]
        summary = row['dcf_scenario_range']
        self.assertEqual((summary['available'], summary['blocked'], summary['out_of_range']), (2, 0, 1))
        self.assertEqual(summary['minimum_per_share'], row['dcf_scenarios'][0]['dcf']['intrinsic_per_share'])
        self.assertEqual(summary['maximum_per_share'], summary['minimum_per_share'])
        self.assertEqual(summary['minimum_scenarios'], ['cautious', 'same'])
        self.assertEqual(summary['maximum_scenarios'], ['cautious', 'same'])
        self.assertEqual(row['dcf_scenarios'][2]['status'], 'OUT_OF_RANGE')

    def test_validate_even_when_no_fundamentals(self):
        for invalid in ([], self.scenarios * 11, [self.scenarios[0]] * 2,
                        [dict(self.scenarios[0], name=' ')],
                        [dict(self.scenarios[0], discount=.01)],
                        [dict(self.scenarios[0], growth='bad')],
                        [dict(self.scenarios[0], extra=1)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                evaluate({}, {**self.payload, 'dcf_scenarios': invalid})

    def test_scenario_screens_match_observations_and_forward_horizon(self):
        result = evaluate(self.doc, {**self.payload, 'dcf_scenarios': self.scenarios,
                                    'forward_days': 365, 'max_forward_delay_days': 400})
        for i, summary in enumerate(result['scenario_screens']):
            rows = result['observations']
            decisions = [row['dcf_scenarios'][i]['screen_selected'] for row in rows]
            returns = [row['forward_return'] for row, selected in zip(rows, decisions)
                       if selected is True and row['forward_return'] is not None]
            self.assertEqual(summary['selected'], sum(x is True for x in decisions))
            self.assertEqual(summary['rejected'], sum(x is False for x in decisions))
            self.assertEqual(summary['undecidable'], sum(x is None for x in decisions))
            self.assertEqual(summary['selected_intervals'], len(returns))
            self.assertEqual(summary['mean_return'], sum(x / len(returns) for x in returns)
                             if returns else None)


if __name__ == '__main__':
    unittest.main()
