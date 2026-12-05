import unittest

from buffettvalue.sec import summarize, net_debt, NET_DEBT_TAGS
from test_sec import document, fact
from test_research_cli import inputs


class FilingProvenanceTests(unittest.TestCase):
    def test_bad_balance_accession_duplicate_suspends_dcf_until_correction(self):
        from buffettvalue.research_cli import evaluate
        for bad in (None, '', '  ', 42, False):
            with self.subTest(accession=bad):
                doc, payload = inputs()
                for tag, value in zip(NET_DEBT_TAGS, (30, 80, 20)):
                    doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
                        val=value, filed='2026-02-15', end='2025-12-31',
                        form='10-K', accn='a')]}}
                rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
                rows.append(dict(rows[0], filed='2026-03-02', accn=bad))
                rows.append(dict(rows[0], filed='2026-03-02', accn='b'))
                for tag in NET_DEBT_TAGS[1:]:
                    entries = doc['facts']['us-gaap'][tag]['units']['USD']
                    entries.append(dict(entries[0], filed='2026-03-02', accn='b'))
                for tag in NET_DEBT_TAGS:
                    entries = doc['facts']['us-gaap'][tag]['units']['USD']
                    entries.append(dict(entries[0], filed='2026-04-01', accn='c'))
                payload.update(net_debt_source='SEC', prices=[
                    dict(date=day, price=10, currency='USD') for day in
                    ('2026-03-02', '2026-03-03', '2026-04-02')])
                before, invalid, corrected = evaluate(doc, payload)['observations']
                self.assertIsNotNone(before['dcf'])
                self.assertEqual(invalid['net_debt']['status'], 'UNRESOLVED')
                self.assertIsNone(invalid['dcf'])
                self.assertIsNone(invalid['screen_selected'])
                self.assertEqual(corrected['net_debt']['status'], 'AVAILABLE')
                self.assertIsNotNone(corrected['dcf'])

    def test_malformed_latest_shares_suspend_and_recover(self):
        from buffettvalue.research_cli import evaluate
        for malformed in ({'start': '2025-01-01'}, {'accn': ''}, {'accn': 42}):
            with self.subTest(malformed=malformed):
                doc, payload = inputs()
                rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
                latest = max(rows, key=lambda row: (row['end'], row['filed']))
                rows.append(dict(latest, filed='2026-03-02', **malformed))
                rows.append(dict(latest, filed='2026-04-01'))
                payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                                     ('2026-03-02', '2026-03-03', '2026-04-02')]
                before, invalid, corrected = evaluate(doc, payload)['observations']
                self.assertIsNotNone(before['dcf'])
                self.assertEqual(invalid['freshness']['shares_status'], 'UNRESOLVED')
                self.assertIsNotNone(invalid['quality']['score'])
                self.assertIsNone(invalid['dcf'])
                self.assertIsNone(invalid['screen_selected'])
                self.assertIsNotNone(corrected['dcf'])

    def test_invalid_accession_revision_blocks_fcf_until_corrected(self):
        for bad in ('', 42, False):
            with self.subTest(accession=bad):
                doc = document()
                rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
                rows[:] = [fact(100, '2026-02-15'),
                           dict(fact(150, '2026-04-01'), accn=bad),
                           fact(160, '2026-05-01')]
                doc['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD'].append(fact(20, '2026-05-01'))
                self.assertEqual(summarize(doc, '2026-03-31')['latest_fcf_status'], 'AVAILABLE')
                self.assertEqual(summarize(doc, '2026-04-01')['latest_fcf_status'], 'UNRESOLVED')
                self.assertEqual(summarize(doc, '2026-05-01')['annual_fcf'][0]['free_cash_flow_usd'], 140)

    def test_same_accession_cannot_have_different_filing_dates(self):
        doc = document()
        for tag, filed in (('NetCashProvidedByUsedInOperatingActivities', '2026-02-15'),
                           ('PaymentsToAcquirePropertyPlantAndEquipment', '2026-02-16')):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            rows[:] = [dict(rows[0], filed=filed, accn='same')]
        self.assertEqual(summarize(doc, '2026-03-01')['latest_fcf_status'], 'UNRESOLVED')
        for tag, value, filed in zip(NET_DEBT_TAGS, (30, 80, 20),
                                     ('2026-02-15', '2026-02-15', '2026-02-16')):
            doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
                val=value, filed=filed, end='2025-12-31', form='10-K', accn='same')]}}
        self.assertEqual(net_debt(doc, '2026-03-01')['status'], 'UNRESOLVED')

    def test_revision_suspends_research_dcf_and_screen_with_one_day_lag(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        latest = max(rows, key=lambda row: row['end'])
        rows.append(dict(latest, filed='2026-03-02', accn='', val=999))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03')]
        from buffettvalue.research_cli import evaluate
        result = evaluate(doc, payload)
        first, second = result['observations']
        self.assertIsNotNone(first['dcf'])
        self.assertTrue(first['screen_selected'])
        self.assertEqual(second['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(second['quality']['score'])
        self.assertIsNone(second['dcf'])
        self.assertIsNone(second['screen_selected'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])


if __name__ == '__main__':
    unittest.main()
