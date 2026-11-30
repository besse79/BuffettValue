import unittest

from buffettvalue.sec import NET_DEBT_TAGS, net_debt
from buffettvalue.research import backtest
from test_sec import document


def add_balance(doc, values=(30, 80, 20), filed='2026-02-15', end='2025-12-31', accn='a'):
    for tag, value in zip(NET_DEBT_TAGS, values):
        entry = {'val': value, 'filed': filed, 'end': end, 'form': '10-K', 'accn': accn}
        doc['facts']['us-gaap'].setdefault(tag, {'units': {'USD': []}})['units']['USD'].append(entry)


class SecNetDebtTests(unittest.TestCase):
    def test_filing_cutoff_and_net_cash(self):
        doc = document()
        add_balance(doc, (30, 80, 150))
        self.assertEqual(net_debt(doc, '2026-02-14')['status'], 'MISSING')
        result = net_debt(doc, '2026-02-15')
        self.assertEqual(result['value_usd'], -40)
        self.assertEqual(result['accession'], 'a')

    def test_partial_amendment_and_conflicts_fail_closed(self):
        doc = document()
        add_balance(doc)
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], val=40, filed='2026-03-01', accn='b'))
        self.assertEqual(net_debt(doc, '2026-03-01')['status'], 'UNRESOLVED')
        add_balance(doc, (40, 80, 20), filed='2026-03-02', accn='c')
        self.assertEqual(net_debt(doc, '2026-03-02')['value_usd'], 100)
        rows.append(dict(rows[-1], val=41))
        self.assertEqual(net_debt(doc, '2026-03-02')['status'], 'UNRESOLVED')

    def test_missing_new_component_and_invalid_values_do_not_fall_back(self):
        for value in (None, -1, float('nan')):
            doc = document()
            add_balance(doc)
            add_balance(doc, (value, 80, 20), filed='2027-02-15', end='2026-12-31', accn='b')
            self.assertEqual(net_debt(doc, '2027-03-01')['status'], 'UNRESOLVED')
        doc = document()
        add_balance(doc)
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], end='2026-12-31', filed='2027-02-15', accn='b'))
        self.assertEqual(net_debt(doc, '2027-03-01')['status'], 'UNRESOLVED')

    def test_research_lag_freshness_and_source_conflict(self):
        doc = document()
        add_balance(doc)
        prices = [{'date': day, 'price': 10, 'currency': 'USD'} for day in
                  ('2026-02-15', '2026-02-16', '2026-03-01')]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10,
                    net_debt_usd=0, net_debt_source='SEC', max_net_debt_age_days=50)
        first, second, last = backtest(doc, prices, **args)['observations']
        self.assertEqual(first['net_debt']['status'], 'MISSING')
        self.assertEqual(second['net_debt']['status'], 'AVAILABLE')
        self.assertIsNotNone(second['dcf'])
        self.assertEqual(last['net_debt']['status'], 'STALE')
        self.assertIsNone(last['dcf'])
        with self.assertRaises(ValueError):
            backtest(doc, prices, **dict(args, net_debt_history=[]))


if __name__ == '__main__':
    unittest.main()
