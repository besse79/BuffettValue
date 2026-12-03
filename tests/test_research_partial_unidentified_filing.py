import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.sec import summarize
from test_research_cli import inputs


class PartialUnidentifiedFilingTests(unittest.TestCase):
    def test_partial_revision_blocks_fcf_and_screen_until_pair_corrected(self):
        doc, payload = inputs()
        tags = ('NetCashProvidedByUsedInOperatingActivities',
                'PaymentsToAcquirePropertyPlantAndEquipment')
        operating = doc['facts']['us-gaap'][tags[0]]['units']['USD']
        capex = doc['facts']['us-gaap'][tags[1]]['units']['USD']
        latest_op = max(operating, key=lambda row: row['end'])
        latest_cap = max(capex, key=lambda row: row['end'])
        # Neither the original facts nor revisions carry a filing identifier.
        for rows in (operating, capex):
            for row in rows:
                row.pop('accn', None)
        operating.append(dict(latest_op, filed='2026-03-02', val=200))
        operating.append(dict(latest_op, filed='2026-04-01', val=210))
        capex.append(dict(latest_cap, filed='2026-04-01', val=30))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-02')]
        before, partial, corrected = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(partial['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(partial['quality']['score'])
        self.assertIsNone(partial['dcf'])
        self.assertIsNone(partial['screen_selected'])
        self.assertEqual(corrected['annual_fcf'][-1]['free_cash_flow_usd'], 180)
        self.assertFalse(corrected['annual_fcf'][-1]['provenance_complete'])
        self.assertIsNotNone(corrected['dcf'])

    def test_opposite_partial_revision_also_blocks(self):
        doc, _ = inputs()
        rows = doc['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD']
        latest = max(rows, key=lambda row: row['end'])
        latest.pop('accn', None)
        rows.append(dict(latest, filed='2026-03-02'))
        self.assertEqual(summarize(doc, '2026-03-02')['latest_fcf_status'], 'UNRESOLVED')


if __name__ == '__main__':
    unittest.main()
