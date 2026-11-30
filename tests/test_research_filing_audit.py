import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.sec import summarize
from test_research_cli import inputs
from test_sec import document


class FilingAuditTests(unittest.TestCase):
    def test_fcf_and_shares_provenance_visible_in_research(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities',
                    'PaymentsToAcquirePropertyPlantAndEquipment'):
            for row in doc['facts']['us-gaap'][tag]['units']['USD']:
                row['accn'] = 'filing-' + row['end']
        shares = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        shares[-1]['accn'] = 'shares-filing'
        result = evaluate(doc, payload)
        observation = result['observations'][-1]
        self.assertEqual(observation['annual_fcf'][-1]['accession'], 'filing-2025-12-31')
        self.assertEqual(observation['shares']['accessions'], ['shares-filing'])
        self.assertTrue(observation['shares']['provenance_complete'])
        self.assertIsNotNone(observation['quality']['score'])
        self.assertIsNotNone(observation['dcf'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_simplified_and_mixed_provenance_are_explicit(self):
        doc = document()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        rows.append(dict(rows[0], accn='identified'))
        result = summarize(doc, '2026-03-01')
        self.assertIsNone(result['annual_fcf'][0]['accession'])
        self.assertEqual(result['shares']['accessions'], ['identified'])
        self.assertFalse(result['shares']['provenance_complete'])

    def test_whitespace_accession_blocks_latest_revision_and_recovers(self):
        doc, payload = inputs()
        tags = ('NetCashProvidedByUsedInOperatingActivities',
                'PaymentsToAcquirePropertyPlantAndEquipment')
        for tag in tags:
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            latest = max(rows, key=lambda row: row['end'])
            rows.append(dict(latest, filed='2026-03-02', accn='   '))
            rows.append(dict(latest, filed='2026-04-01', accn='corrected'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-02')]
        before, invalid, corrected = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(invalid['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(invalid['quality']['score'])
        self.assertIsNone(invalid['dcf'])
        self.assertIsNone(invalid['screen_selected'])
        self.assertEqual(corrected['annual_fcf'][-1]['accession'], 'corrected')
        self.assertIsNotNone(corrected['dcf'])
        self.assertIsNotNone(corrected['screen_selected'])


if __name__ == '__main__':
    unittest.main()
