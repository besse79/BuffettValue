import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.sec import net_debt, summarize
from test_research_cli import inputs
from test_sec import document, fact
from test_sec_net_debt import add_balance


class DateIntegrityTests(unittest.TestCase):
    def test_period_after_filing_fails_closed_for_each_input(self):
        for kind in ('operating', 'capex', 'shares', 'debt'):
            with self.subTest(kind=kind):
                doc = document()
                if kind == 'debt':
                    add_balance(doc)
                    rows = doc['facts']['us-gaap']['LongTermDebtCurrent']['units']['USD']
                    rows.append({'val': 1, 'form': '10-Q', 'filed': '2026-04-01',
                                 'end': '2026-04-02', 'accn': 'bad-date'})
                    parse = net_debt
                elif kind == 'shares':
                    rows = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
                    rows.append({'val': 30, 'filed': '2026-04-01', 'end': '2026-04-02'})
                    parse = summarize
                else:
                    tag = ('NetCashProvidedByUsedInOperatingActivities' if kind == 'operating'
                           else 'PaymentsToAcquirePropertyPlantAndEquipment')
                    rows = doc['facts']['us-gaap'][tag]['units']['USD']
                    rows.append(fact(999, '2026-04-01', end='2026-04-02'))
                    parse = summarize
                parse(doc, '2026-03-31')
                with self.assertRaisesRegex(ValueError, 'period end after filing'):
                    parse(doc, '2026-04-01')

    def test_impossible_date_blocks_research_after_filing_lag(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.append(fact(999, '2026-03-01', end='2026-03-02'))
        payload['prices'] = [dict(date=day, price=10, currency='USD')
                             for day in ('2026-02-28', '2026-03-01')]
        evaluate(doc, payload)
        payload['prices'][1]['date'] = '2026-03-02'
        with self.assertRaisesRegex(ValueError, 'period end after filing'):
            evaluate(doc, payload)

    def test_bad_period_end_blocks_only_after_known_filing(self):
        doc, payload = inputs()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.append(fact(999, '2026-03-01', end='bad'))
        self.assertEqual(summarize(doc, '2026-02-28')['latest_fcf_status'], 'AVAILABLE')
        with self.assertRaisesRegex(ValueError, 'period end date'):
            summarize(doc, '2026-03-01')
        payload['prices'] = [dict(date=day, price=10, currency='USD')
                             for day in ('2026-03-01', '2026-03-02')]
        with self.assertRaisesRegex(ValueError, 'period end date'):
            evaluate(doc, payload)

    def test_unknown_filing_date_cannot_be_placed_at_any_cutoff(self):
        for tag in ('NetCashProvidedByUsedInOperatingActivities',
                    'PaymentsToAcquirePropertyPlantAndEquipment'):
            with self.subTest(tag=tag):
                doc = document()
                doc['facts']['us-gaap'][tag]['units']['USD'].append(fact(999, 'bad'))
                with self.assertRaisesRegex(ValueError, 'filing date'):
                    summarize(doc, '2020-01-01')

    def test_shares_and_sec_debt_dates_are_checked(self):
        doc = document()
        shares = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        shares.append({'val': 30, 'filed': '2026-04-01', 'end': None})
        self.assertEqual(summarize(doc, '2026-03-31')['shares']['value'], 10)
        with self.assertRaisesRegex(ValueError, 'period end date'):
            summarize(doc, '2026-04-01')
        doc = document()
        add_balance(doc)
        debt = doc['facts']['us-gaap']['LongTermDebtCurrent']['units']['USD']
        debt.append({'val': 1, 'form': '10-Q', 'filed': 'bad', 'end': '2025-12-31'})
        with self.assertRaisesRegex(ValueError, 'filing date'):
            net_debt(doc, '2026-03-01')

    def test_irrelevant_form_and_future_bad_end_are_ignored(self):
        doc = document()
        rows = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.extend([fact(1, 'bad', form='8-K'), fact(1, '2027-01-01', end='bad')])
        self.assertEqual(summarize(doc, '2026-03-01')['annual_fcf'][0]['free_cash_flow_usd'], 80)

    def test_invalid_facts_structure_is_reported(self):
        for facts in (None, [], {'us-gaap': {'NetCashProvidedByUsedInOperatingActivities':
                                            {'units': {'USD': {}}}}}):
            with self.subTest(facts=facts), self.assertRaisesRegex(ValueError, 'facts structure'):
                summarize({'facts': facts}, '2026-03-01')


if __name__ == '__main__':
    unittest.main()
