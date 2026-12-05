import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.sec import NET_DEBT_TAGS, net_debt, summarize
from test_research_cli import inputs
from test_sec import document


class SameDayFilingsTests(unittest.TestCase):
    def test_same_day_shares_filings_block_dcf_until_later_revision(self):
        doc, payload = inputs()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        latest = max(rows, key=lambda row: row['end'])
        for filed, accn in (('2026-03-02', 'a'), ('2026-03-02', 'b'),
                            ('2026-04-01', 'c')):
            rows.append(dict(latest, filed=filed, accn=accn))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-02')]
        before, ambiguous, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(ambiguous['freshness']['shares_status'], 'UNRESOLVED')
        self.assertIsNotNone(ambiguous['quality']['score'])
        self.assertIn('SHARES_UNRESOLVED', ambiguous['dcf_blockers'])
        self.assertIsNone(ambiguous['dcf'])
        self.assertIsNone(ambiguous['screen_selected'])
        self.assertEqual(recovered['shares']['accessions'], ['c'])
        self.assertIsNotNone(recovered['dcf'])

    def test_share_duplicates_in_one_filing_remain_usable(self):
        doc, _ = inputs()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        latest = max(rows, key=lambda row: row['end'])
        rows.extend([dict(latest, filed='2026-03-02', accn='a')] * 2)
        result = summarize(doc, '2026-03-02')
        self.assertEqual(result['shares_status'], 'AVAILABLE')
        self.assertEqual(result['shares']['accessions'], ['a'])

    def test_same_day_share_ambiguity_across_taxonomies(self):
        doc, _ = inputs()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        latest = max(rows, key=lambda row: row['end'])
        rows.append(dict(latest, filed='2026-03-02', accn='a'))
        doc['facts']['us-gaap']['CommonStockSharesOutstanding'] = {
            'units': {'shares': [dict(latest, filed='2026-03-02', accn='b')]}}
        self.assertEqual(summarize(doc, '2026-03-02')['shares_status'], 'UNRESOLVED')

    def test_complete_same_day_fcf_filings_block_screen_until_resolved(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities',
                    'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            latest = max(rows, key=lambda row: row['end'])
            for filed, accn in (('2026-03-02', 'a'), ('2026-03-02', 'b'),
                                ('2026-04-01', 'c')):
                rows.append(dict(latest, filed=filed, accn=accn))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-02')]
        before, ambiguous, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(ambiguous['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(ambiguous['quality']['score'])
        self.assertIsNone(ambiguous['dcf'])
        self.assertIsNone(ambiguous['screen_selected'])
        self.assertEqual(recovered['annual_fcf'][-1]['accession'], 'c')
        self.assertIsNotNone(recovered['dcf'])

    def test_complete_same_day_debt_filings_block_dcf_until_resolved(self):
        doc, payload = inputs()
        for tag, value in zip(NET_DEBT_TAGS, (30, 80, 20)):
            rows = [dict(val=value, filed=filed, end='2025-12-31',
                         form='10-K', accn=accn) for filed, accn in
                    (('2026-03-02', 'a'), ('2026-03-02', 'b'), ('2026-04-01', 'c'))]
            doc['facts']['us-gaap'][tag] = {'units': {'USD': rows}}
        payload.update(net_debt_source='SEC', prices=[
            dict(date=day, price=10, currency='USD') for day in
            ('2026-03-03', '2026-04-02')])
        ambiguous, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(ambiguous['quality']['score'])
        self.assertIn('NET_DEBT_UNRESOLVED', ambiguous['dcf_blockers'])
        self.assertIsNone(ambiguous['dcf'])
        self.assertIsNone(ambiguous['screen_selected'])
        self.assertEqual(recovered['net_debt']['accession'], 'c')
        self.assertIsNotNone(recovered['dcf'])

    def test_partial_same_day_fcf_filing_blocks_and_later_filing_recovers(self):
        doc, payload = inputs()
        tags = ('NetCashProvidedByUsedInOperatingActivities',
                'PaymentsToAcquirePropertyPlantAndEquipment')
        for tag in tags:
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            latest = max(rows, key=lambda row: row['end'])
            rows.append(dict(latest, filed='2026-03-02', accn='a'))
            rows.append(dict(latest, filed='2026-04-01', accn='c'))
        rows = doc['facts']['us-gaap'][tags[0]]['units']['USD']
        rows.append(dict(rows[-2], accn='b'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-02')]
        before, ambiguous, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(ambiguous['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(ambiguous['quality']['score'])
        self.assertIsNone(ambiguous['dcf'])
        self.assertIsNone(ambiguous['screen_selected'])
        self.assertEqual(recovered['annual_fcf'][-1]['accession'], 'c')
        self.assertIsNotNone(recovered['dcf'])

    def test_partial_same_day_debt_filing_blocks_and_later_recovers(self):
        doc = document()
        for tag, value in zip(NET_DEBT_TAGS, (30, 80, 20)):
            rows = [dict(val=value, filed='2026-03-02', end='2025-12-31',
                         form='10-K', accn='a'),
                    dict(val=value, filed='2026-04-01', end='2025-12-31',
                         form='10-K/A', accn='c')]
            doc['facts']['us-gaap'][tag] = {'units': {'USD': rows}}
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], accn='b'))
        self.assertEqual(net_debt(doc, '2026-03-02')['status'], 'UNRESOLVED')
        self.assertEqual(net_debt(doc, '2026-04-01')['value_usd'], 90)

    def test_ambiguous_debt_blocks_dcf_but_not_quality(self):
        doc, payload = inputs()
        for tag, value in zip(NET_DEBT_TAGS, (30, 80, 20)):
            rows = [dict(val=value, filed='2026-03-02', end='2025-12-31',
                         form='10-K', accn='a'),
                    dict(val=value, filed='2026-04-01', end='2025-12-31',
                         form='10-K/A', accn='c')]
            doc['facts']['us-gaap'][tag] = {'units': {'USD': rows}}
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], accn='b'))
        payload.update(net_debt_source='SEC', prices=[
            dict(date=day, price=10, currency='USD') for day in
            ('2026-03-03', '2026-04-02')])
        ambiguous, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(ambiguous['quality']['score'])
        self.assertIn('NET_DEBT_UNRESOLVED', ambiguous['dcf_blockers'])
        self.assertIsNone(ambiguous['dcf'])
        self.assertIsNone(ambiguous['screen_selected'])
        self.assertIsNotNone(recovered['dcf'])

    def test_mixed_missing_fcf_provenance_is_visible(self):
        doc = document()
        for tag in ('NetCashProvidedByUsedInOperatingActivities',
                    'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            rows.append(dict(rows[0], accn='a'))
        row = summarize(doc, '2026-03-01')['annual_fcf'][0]
        self.assertEqual(row['accession'], 'a')
        self.assertFalse(row['provenance_complete'])


if __name__ == '__main__':
    unittest.main()
