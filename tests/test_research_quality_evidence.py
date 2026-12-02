import unittest

from buffettvalue.research import quality_score
from buffettvalue.research_cli import evaluate
from test_research_cli import inputs
from test_sec import fact


class QualityEvidenceTests(unittest.TestCase):
    def test_points_reconcile_and_only_last_five_years_are_used(self):
        values = [999, 4, 0, -1, 2, 5]
        rows = [dict(period_start=f'{year}-01-01', period_end=f'{year}-12-31',
                     free_cash_flow_usd=value) for year, value in zip(range(2020, 2026), values)]
        result = quality_score(rows)
        self.assertEqual([x['positive_fcf_point'] for x in result['evidence']], [1, 0, 0, 1, 1])
        self.assertEqual(result['growth_point'], 1)
        self.assertEqual(result['score'], sum(x['positive_fcf_point'] for x in result['evidence']) + result['growth_point'])
        self.assertEqual(result['evidence'][0]['period_end'], '2021-12-31')
        self.assertNotIn('evidence', quality_score(rows[-4:]))

    def test_evidence_tracks_available_filings_and_blocks_on_unresolved_revision(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities', 'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            rows.append(fact(None, '2026-04-01'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-01', '2026-04-01', '2026-04-02', '2026-08-16')]
        before, same_day, blocked, corrected = evaluate(doc, payload)['observations']
        for observation in (before, same_day):
            evidence = observation['quality']['evidence']
            self.assertEqual(len(evidence), 5)
            self.assertEqual(evidence[-1]['free_cash_flow_usd'], 80)
            self.assertEqual(evidence[-1]['operating_filed'], '2026-02-15')
            self.assertFalse(evidence[-1]['provenance_complete'])
            self.assertIsNotNone(observation['dcf'])
        self.assertNotIn('evidence', blocked['quality'])
        self.assertIsNone(blocked['screen_selected'])
        self.assertEqual(corrected['quality']['evidence'][-1]['free_cash_flow_usd'], 900)
        self.assertEqual(corrected['quality']['evidence'][-1]['operating_filed'], '2026-08-15')
        self.assertIsNotNone(corrected['dcf'])


if __name__ == '__main__':
    unittest.main()
