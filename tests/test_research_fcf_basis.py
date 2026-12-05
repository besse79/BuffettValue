import unittest

from buffettvalue.research_cli import evaluate
from buffettvalue.valuation import dcf, implied_growth
from test_research_cli import inputs


class FcfBasisTests(unittest.TestCase):
    def test_minimum_drives_dcf_scenarios_and_screen_at_each_cutoff(self):
        doc, payload = inputs()
        operating = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        next(row for row in operating if row['end'] == '2023-12-31')['val'] = 1
        scenario = dict(name='case', growth=.01, discount=.12, terminal_growth=.01, years=5)
        result = evaluate(doc, {**payload, 'fcf_basis': 'five_year_minimum',
                                'dcf_scenarios': [scenario]})
        self.assertIsNone(result['observations'][0]['dcf'])
        for row in result['observations'][1:]:
            values = [item['free_cash_flow_usd'] for item in row['annual_fcf'][-5:]]
            minimum = min(values)
            self.assertLess(minimum, 0)
            self.assertEqual(row['fcf_basis']['value_usd'], minimum)
            self.assertEqual(row['fcf_basis']['period_ends'],
                             [item['period_end'] for item in row['annual_fcf'][-5:]])
            self.assertEqual(row['dcf'], dcf(minimum, payload['growth'], payload['discount'],
                             payload['terminal_growth'], payload['years'], 0,
                             row['shares']['value'], row['price_usd']))
            self.assertEqual(row['dcf_scenarios'][0]['dcf'], dcf(
                minimum, scenario['growth'], scenario['discount'], scenario['terminal_growth'],
                scenario['years'], 0, row['shares']['value'], row['price_usd']))
            self.assertEqual(row['implied_growth']['status'], 'NONPOSITIVE_FCF')
            self.assertIsNone(row['screen_selected'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_minimum_requires_fresh_contiguous_history(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities', 'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            next(row for row in rows if row['end'] == '2023-12-31')['start'] = '2023-01-15'
        row = evaluate(doc, {**payload, 'fcf_basis': 'five_year_minimum'})['observations'][1]
        self.assertEqual(row['quality']['reason'], 'NONCONSECUTIVE_HISTORY')
        self.assertIn('FCF_BASIS_UNAVAILABLE', row['dcf_blockers'])
        self.assertIsNone(row['dcf'])
        stale = evaluate(doc, {**payload, 'fcf_basis': 'five_year_minimum',
                               'max_fcf_age_days': 0})['observations'][1]
        self.assertEqual(stale['freshness']['fcf_status'], 'STALE')
        self.assertIsNone(stale['fcf_basis']['value_usd'])

    def test_minimum_respects_filing_lag_and_amendments(self):
        doc, payload = inputs()
        for tag, value in (('NetCashProvidedByUsedInOperatingActivities', 10),
                           ('PaymentsToAcquirePropertyPlantAndEquipment', 20)):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            original = next(row for row in rows if row['end'] == '2023-12-31')
            rows.append(dict(original, val=value, filed='2026-03-02', form='10-K/A'))
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-01', '2026-03-02', '2026-03-03')]
        rows = evaluate(doc, {**payload, 'fcf_basis': 'five_year_minimum'})['observations']
        self.assertEqual([row['fcf_basis']['value_usd'] for row in rows], [80, 80, -10])
        self.assertIsNotNone(rows[1]['screen_selected'])
        self.assertIsNone(rows[2]['screen_selected'])

    def test_median_uses_five_available_periods_for_all_valuations(self):
        doc, payload = inputs()
        operating = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        next(row for row in operating if row['end'] == '2023-12-31')['val'] = 10000
        scenario = dict(name='case', growth=.01, discount=.12, terminal_growth=.01, years=5)
        rows = evaluate(doc, {**payload, 'fcf_basis': 'five_year_median',
                              'dcf_scenarios': [scenario]})['observations']
        for row in rows[1:]:
            values = [item['free_cash_flow_usd'] for item in row['annual_fcf'][-5:]]
            median = sorted(values)[2]
            self.assertEqual(row['fcf_basis']['value_usd'], median)
            self.assertEqual(row['fcf_basis']['period_ends'],
                             [item['period_end'] for item in row['annual_fcf'][-5:]])
            self.assertEqual(row['dcf'], dcf(median, payload['growth'], payload['discount'],
                                            payload['terminal_growth'], payload['years'], 0,
                                            row['shares']['value'], row['price_usd']))
            self.assertEqual(row['dcf_scenarios'][0]['dcf'],
                             dcf(median, scenario['growth'], scenario['discount'],
                                 scenario['terminal_growth'], scenario['years'], 0,
                                 row['shares']['value'], row['price_usd']))
            self.assertEqual(row['implied_growth'],
                             implied_growth(median, payload['discount'], payload['terminal_growth'],
                                            payload['years'], 0, row['shares']['value'], row['price_usd']))
        self.assertNotEqual(rows[1]['fcf_basis']['value_usd'],
                            evaluate(doc, {**payload, 'fcf_basis': 'five_year_average'})['observations'][1]['fcf_basis']['value_usd'])
        self.assertIsNone(rows[0]['dcf'])

    def test_median_requires_contiguous_fresh_fcf_and_recovers(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities', 'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            next(row for row in rows if row['end'] == '2023-12-31')['start'] = '2023-01-15'
        row = evaluate(doc, {**payload, 'fcf_basis': 'five_year_median'})['observations'][1]
        self.assertEqual(row['quality']['reason'], 'NONCONSECUTIVE_HISTORY')
        self.assertIn('FCF_BASIS_UNAVAILABLE', row['dcf_blockers'])
        self.assertIsNone(row['screen_selected'])
        stale = evaluate(doc, {**payload, 'fcf_basis': 'five_year_median',
                               'max_fcf_age_days': 0})['observations'][1]
        self.assertEqual(stale['freshness']['fcf_status'], 'STALE')
        self.assertIsNone(stale['fcf_basis']['value_usd'])

    def test_gap_between_fiscal_periods_blocks_score_and_average(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities', 'PaymentsToAcquirePropertyPlantAndEquipment'):
            for fact in doc['facts']['us-gaap'][tag]['units']['USD']:
                if fact['end'] == '2023-12-31':
                    fact['start'] = '2023-01-15'
        row = evaluate(doc, {**payload, 'fcf_basis': 'five_year_average'})['observations'][1]
        self.assertEqual(len(row['annual_fcf']), 5)
        self.assertEqual(row['quality']['reason'], 'NONCONSECUTIVE_HISTORY')
        self.assertIsNone(row['dcf'])
        self.assertIn('FCF_BASIS_UNAVAILABLE', row['dcf_blockers'])
        self.assertIsNone(row['screen_selected'])
        # Latest-FCF valuation remains possible, but cannot yield a screen decision.
        latest = evaluate(doc, payload)['observations'][1]
        self.assertIsNotNone(latest['dcf'])
        self.assertIsNone(latest['screen_selected'])

    def test_average_tracks_filing_cutoff_and_drives_all_valuations(self):
        doc, payload = inputs()
        scenario = dict(name='case', growth=.01, discount=.12, terminal_growth=.01, years=5)
        result = evaluate(doc, {**payload, 'fcf_basis': 'five_year_average',
                                'dcf_scenarios': [scenario]})
        first, before, after = result['observations']
        self.assertIsNone(first['dcf'])
        for row in (before, after):
            values = [r['free_cash_flow_usd'] for r in row['annual_fcf'][-5:]]
            average = sum(v / 5 for v in values)
            self.assertEqual(row['fcf_basis']['value_usd'], average)
            self.assertEqual(row['fcf_basis']['period_ends'],
                             [r['period_end'] for r in row['annual_fcf'][-5:]])
            args = (average, payload['growth'], payload['discount'], payload['terminal_growth'],
                    payload['years'], 0, row['shares']['value'], row['price_usd'])
            self.assertEqual(row['dcf'], dcf(*args))
            self.assertEqual(row['implied_growth'], implied_growth(args[0], *args[2:]))
            self.assertEqual(row['dcf_scenarios'][0]['dcf'],
                             dcf(average, scenario['growth'], scenario['discount'],
                                 scenario['terminal_growth'], scenario['years'], 0,
                                 row['shares']['value'], row['price_usd']))
        self.assertNotEqual(before['fcf_basis']['value_usd'], after['fcf_basis']['value_usd'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_insufficient_or_discontinuous_history_blocks_and_default_is_unchanged(self):
        doc, payload = inputs()
        for tag in ('NetCashProvidedByUsedInOperatingActivities', 'PaymentsToAcquirePropertyPlantAndEquipment'):
            rows = doc['facts']['us-gaap'][tag]['units']['USD']
            rows[:] = [r for r in rows if r.get('end') != '2022-12-31']
        baseline = evaluate(doc, payload)
        self.assertEqual(baseline, evaluate(doc, {**payload, 'fcf_basis': 'latest'}))
        rows = evaluate(doc, {**payload, 'fcf_basis': 'five_year_average'})['observations']
        self.assertTrue(any(r['freshness']['fcf_status'] == 'FRESH' for r in rows))
        for row in rows:
            self.assertIsNone(row['dcf'])
            self.assertIsNone(row['screen_selected'])
            if row['freshness']['fcf_status'] == 'FRESH':
                self.assertIn('FCF_BASIS_UNAVAILABLE', row['dcf_blockers'])
        for invalid in ('average', None, 1):
            with self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'fcf_basis': invalid})


if __name__ == '__main__':
    unittest.main()
