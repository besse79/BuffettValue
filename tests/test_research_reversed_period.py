import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs
from test_sec import fact


class ReversedPeriodTests(unittest.TestCase):
    def test_reversed_revision_blocks_quality_and_dcf_until_corrected(self):
        for tag in ('NetCashProvidedByUsedInOperatingActivities',
                    'PaymentsToAcquirePropertyPlantAndEquipment'):
            with self.subTest(tag=tag):
                doc, payload = inputs()
                rows = doc['facts']['us-gaap'][tag]['units']['USD']
                rows.append(fact(100, '2026-04-01', start='2026-01-01'))
                payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                                     ('2026-04-01', '2026-04-02', '2026-08-15', '2026-08-16')]
                before, blocked, same_day, corrected = evaluate(doc, payload)['observations']
                self.assertTrue(before['screen_selected'])
                for row in (blocked, same_day):
                    self.assertEqual(row['freshness']['fcf_status'], 'UNRESOLVED')
                    self.assertIsNone(row['quality']['score'])
                    self.assertIsNone(row['dcf'])
                    self.assertIsNone(row['screen_selected'])
                self.assertTrue(corrected['screen_selected'])

    def test_valid_quarterly_fact_is_not_an_invalid_annual_revision(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.append(fact(30, '2026-04-01', start='2025-10-01'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-04-01', '2026-04-02')]
        self.assertTrue(evaluate(doc, payload)['observations'][1]['screen_selected'])

    def test_reversed_unknown_period_overlapping_prior_year_blocks_score(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.append(fact(10, '2026-04-01', end='2024-06-30', start='2024-07-01'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-04-01', '2026-04-02')]
        before, after = evaluate(doc, payload)['observations']
        self.assertTrue(before['screen_selected'])
        self.assertIsNone(after['quality']['score'])
        self.assertIsNone(after['screen_selected'])
        self.assertIsNotNone(after['dcf'])


if __name__ == '__main__':
    unittest.main()
