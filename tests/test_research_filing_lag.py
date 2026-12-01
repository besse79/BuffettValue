import unittest

from buffettvalue.research import backtest
from buffettvalue.research_cli import evaluate
from test_research_cli import inputs
from test_sec_net_debt import add_balance


class FilingLagTests(unittest.TestCase):
    def test_lag_applies_to_fcf_shares_and_sec_debt_at_inclusive_cutoff(self):
        doc, payload = inputs()
        add_balance(doc)
        payload.update(prices=[dict(date=day, price=10, currency='USD') for day in
                               ('2026-02-17', '2026-02-18')],
                       net_debt_source='SEC', sec_filing_lag_days=3)
        result = evaluate(doc, payload)
        before, boundary = result['observations']
        self.assertEqual(result['sec_filing_lag_days'], 3)
        self.assertEqual(before['fundamentals_as_of'], '2026-02-14')
        self.assertEqual(before['freshness']['shares_status'], 'MISSING')
        self.assertEqual(before['net_debt']['status'], 'MISSING')
        self.assertIsNone(before['dcf'])
        self.assertIsNone(before['screen_selected'])
        self.assertEqual(boundary['fundamentals_as_of'], '2026-02-15')
        self.assertEqual(boundary['annual_fcf'][-1]['free_cash_flow_usd'], 80)
        self.assertEqual(boundary['shares']['value'], 10)
        self.assertEqual(boundary['net_debt']['value_usd'], 90)
        self.assertEqual(boundary['quality']['score'], 5)
        self.assertIsNotNone(boundary['dcf'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_default_and_validation(self):
        doc, payload = inputs()
        default = evaluate(doc, payload)
        explicit = evaluate(doc, dict(payload, sec_filing_lag_days=1))
        self.assertEqual(default, explicit)
        for lag in (0, -1, True, 1.5, '2', 10**20):
            with self.subTest(lag=lag), self.assertRaises(ValueError):
                evaluate(doc, dict(payload, sec_filing_lag_days=lag))
        with self.assertRaises(ValueError):
            backtest(doc, [dict(date=day, price=1, currency='USD') for day in
                           ('0001-01-02', '0001-01-03')], growth=0, discount=.1,
                     terminal_growth=0, years=1, net_debt_usd=0, sec_filing_lag_days=2)


if __name__ == '__main__':
    unittest.main()
