import unittest

from buffettvalue.research import quality_score
from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


def rows(values):
    return [dict(period_start=f'{year}-01-01', period_end=f'{year}-12-31',
                 free_cash_flow_usd=value)
            for year, value in zip(range(2021, 2026), values)]


class QualityResilienceTests(unittest.TestCase):
    def test_resilience_and_score_use_same_five_periods(self):
        result = quality_score(rows([10, 0, -5, 3, -1]))
        self.assertEqual(result['score'], 2)
        self.assertEqual(result['resilience'], {
            'mean_fcf_usd': 1.4, 'median_fcf_usd': 0,
            'minimum_fcf_usd': -5, 'maximum_fcf_usd': 10,
            'nonpositive_fcf_years': 3, 'fcf_improvement_years': 1,
            'longest_nonpositive_streak': 2, 'longest_fcf_decline_streak': 2})

    def test_large_finite_mean_and_invalid_values(self):
        self.assertAlmostEqual(quality_score(rows([1e308] * 5))['resilience']['mean_fcf_usd'] / 1e308, 1)
        for value in (None, True, float('nan'), float('inf'), 10**400):
            with self.subTest(value=value):
                self.assertEqual(quality_score(rows([1, 2, value, 4, 5]))['reason'], 'INVALID_FCF')
        bad = rows([1] * 5)
        del bad[0]['period_end']
        self.assertEqual(quality_score(bad)['reason'], 'NONCONSECUTIVE_HISTORY')

    def test_backtest_exposes_only_cutoff_available_evidence(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-01', '2026-04-02')]
        result = evaluate(doc, payload)
        for observation in result['observations']:
            quality = observation['quality']
            values = [item['free_cash_flow_usd'] for item in quality['evidence']]
            self.assertAlmostEqual(quality['resilience']['mean_fcf_usd'], sum(values) / 5)
            self.assertEqual(quality['resilience']['minimum_fcf_usd'], min(values))
        self.assertTrue(result['research_only'])
        self.assertFalse(result['paper_eligible'])


if __name__ == '__main__':
    unittest.main()
