import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class ShareFormTests(unittest.TestCase):
    def test_unsupported_latest_form_blocks_dcf_until_periodic_filing(self):
        doc, payload = inputs()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        rows[:] = [dict(rows[0], form='10-K', accn='annual')]
        rows.extend([
            dict(val=5, end='2026-03-01', filed='2026-03-02', form='8-K', accn='event'),
            dict(val=12, end='2026-03-31', filed='2026-04-15', form='10-Q', accn='quarter'),
        ])
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-02', '2026-03-03', '2026-04-16')]
        before, blocked, recovered = evaluate(doc, payload)['observations']
        self.assertIsNotNone(before['dcf'])
        self.assertEqual(blocked['freshness']['shares_status'], 'UNRESOLVED')
        self.assertIsNotNone(blocked['quality']['score'])
        self.assertIsNone(blocked['dcf'])
        self.assertIsNone(blocked['screen_selected'])
        self.assertEqual(recovered['shares']['value'], 12)
        self.assertIsNotNone(recovered['dcf'])
        self.assertFalse(evaluate(doc, payload)['paper_eligible'])

    def test_same_day_unsupported_duplicate_cannot_be_ignored(self):
        doc, payload = inputs()
        rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        rows[:] = [dict(rows[0], form='10-K', accn='same'),
                   dict(rows[0], form='8-K', accn='same')]
        observation = evaluate(doc, payload)['observations'][1]
        self.assertEqual(observation['freshness']['shares_status'], 'UNRESOLVED')
        self.assertIsNone(observation['dcf'])


if __name__ == '__main__':
    unittest.main()
