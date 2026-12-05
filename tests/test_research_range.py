import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class ResearchRangeTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.payload = inputs()
        rows = self.doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        for row in rows:
            if row['end'] == '2025-12-31':
                row['val'] = 1e10

    def test_primary_overflow_blocks_only_affected_observations(self):
        self.payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                                  ('2026-03-01', '2026-03-02', '2026-03-03')]
        self.payload['assumptions_history'] = [
            dict(available_date='2026-02-28', growth=.03, discount=.1, terminal_growth=.02, years=10),
            dict(available_date='2026-03-02', growth=1e30, discount=.1, terminal_growth=.02, years=10)]
        self.payload['dcf_scenarios'] = [dict(name='base', growth=0, discount=.1,
                                               terminal_growth=.02, years=10)]
        result = evaluate(self.doc, self.payload)
        earlier, affected = result['observations'][1:]
        self.assertIsNotNone(earlier['dcf'])
        self.assertIsNone(affected['dcf'])
        self.assertEqual(affected['dcf_blockers'], ['DCF_OUT_OF_RANGE'])
        self.assertIn('DCF_OUT_OF_RANGE', affected['screen_reasons'])
        self.assertIsNone(affected['screen_selected'])
        self.assertIsNotNone(affected['quality']['score'])
        self.assertEqual(affected['dcf_scenarios'][0]['status'], 'AVAILABLE')
        self.assertIsNotNone(affected['dcf_scenarios'][0]['dcf'])
        self.assertIsNotNone(affected['dcf_scenarios'][0]['screen_selected'])
        self.assertEqual(result['screen']['reason_counts']['DCF_OUT_OF_RANGE'], 1)
        self.assertFalse(result['paper_eligible'])

    def test_overflowing_scenario_does_not_change_base_or_other_scenarios(self):
        baseline = evaluate(self.doc, self.payload)
        self.payload['dcf_scenarios'] = [
            dict(name='extreme', growth=1e30, discount=.1, terminal_growth=.02, years=10),
            dict(name='normal', growth=.03, discount=.1, terminal_growth=.02, years=10)]
        result = evaluate(self.doc, self.payload)
        self.assertEqual(result['screen'], baseline['screen'])
        row = result['observations'][-1]
        self.assertEqual(row['dcf'], baseline['observations'][-1]['dcf'])
        self.assertEqual(row['dcf_scenarios'][0]['status'], 'OUT_OF_RANGE')
        self.assertIsNone(row['dcf_scenarios'][0]['dcf'])
        self.assertEqual(row['dcf_scenarios'][1]['status'], 'AVAILABLE')
        self.assertEqual(row['dcf_scenarios'][1]['dcf'], row['dcf'])


if __name__ == '__main__':
    unittest.main()
