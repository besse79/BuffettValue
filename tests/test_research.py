import unittest
from buffettvalue.research import backtest, quality_score
from test_sec import document


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.doc = document()
        self.prices = [{"date": "2026-02-15", "price": 10, "currency": "USD"},
                       {"date": "2026-03-01", "price": 12, "currency": "USD"},
                       {"date": "2026-09-01", "price": 15, "currency": "USD"}]
        self.assumptions = dict(growth=.03, discount=.10, terminal_growth=.02,
                                years=10, net_debt_usd=0)

    def test_filing_cutoff_and_amendment(self):
        result = backtest(self.doc, self.prices, **self.assumptions)
        first, second, third = result['observations']
        self.assertIsNone(first['dcf'])
        self.assertEqual(second['annual_fcf'][0]['free_cash_flow_usd'], 80)
        self.assertEqual(third['annual_fcf'][0]['free_cash_flow_usd'], 900)
        self.assertAlmostEqual(first['next_price_return'], .2)
        self.assertIsNone(third['next_price_return'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_quality_requires_consecutive_history(self):
        rows = [dict(period_end=f'{year}-12-31', free_cash_flow_usd=value)
                for year, value in zip(range(2021, 2026), [1, 2, -1, 4, 5])]
        self.assertEqual(quality_score(rows)['score'], 5)
        self.assertIsNone(quality_score(rows[:-1])['score'])
        rows[2]['period_end'] = '2020-12-31'
        self.assertEqual(quality_score(rows)['reason'], 'NONCONSECUTIVE_HISTORY')

    def test_rejects_invalid_prices(self):
        for prices in ([self.prices[1], self.prices[0]],
                       [self.prices[0], dict(self.prices[1], currency='EUR')],
                       [self.prices[0], dict(self.prices[1], price=float('nan'))]):
            with self.subTest(prices=prices), self.assertRaises(ValueError):
                backtest(self.doc, prices, **self.assumptions)

    def test_invalid_assumptions_rejected_even_without_fundamentals(self):
        with self.assertRaises(ValueError):
            backtest({}, self.prices, **dict(self.assumptions, discount=.02))

    def test_missing_fundamentals_does_not_fabricate_valuation(self):
        result = backtest({}, self.prices, **self.assumptions)
        self.assertTrue(all(row['dcf'] is None for row in result['observations']))

    def test_overlapping_periods_cannot_feed_backtest_valuation(self):
        from test_sec import fact
        for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 110),
                           ("PaymentsToAcquirePropertyPlantAndEquipment", 25)):
            self.doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                fact(value, "2026-02-16", start="2025-01-02"))
        result = backtest(self.doc, self.prices, **self.assumptions)
        self.assertIsNone(result["observations"][1]["dcf"])
        self.assertIsNone(result["observations"][1]["quality"]["score"])
        self.assertFalse(result["paper_eligible"])
