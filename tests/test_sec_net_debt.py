import unittest

from buffettvalue.sec import (ADDITIONAL_DEBT_TAGS, NET_DEBT_TAGS,
                              UNMODELED_DEBT_TAGS, net_debt)
from test_research_cli import inputs
from buffettvalue.research import backtest, screen_backtest
from buffettvalue.research_cli import evaluate
from test_sec import document


def add_balance(doc, values=(30, 80, 20), filed='2026-02-15', end='2025-12-31', accn='a'):
    for tag, value in zip(NET_DEBT_TAGS, values):
        entry = {'val': value, 'filed': filed, 'end': end, 'form': '10-K', 'accn': accn}
        doc['facts']['us-gaap'].setdefault(tag, {'units': {'USD': []}})['units']['USD'].append(entry)


class SecNetDebtTests(unittest.TestCase):
    def test_previously_reported_obligation_cannot_disappear_from_new_balance(self):
        doc, payload = inputs()
        add_balance(doc)
        tag = UNMODELED_DEBT_TAGS[0]
        rows = [dict(val=15, filed='2026-02-15', end='2025-12-31',
                     form='10-K', accn='a'),
                dict(val=0, filed='2027-03-01', end='2026-12-31',
                     form='10-K/A', accn='c')]
        doc['facts']['us-gaap'][tag] = {'units': {'USD': rows}}
        add_balance(doc, filed='2027-02-15', end='2026-12-31', accn='b')
        add_balance(doc, filed='2027-03-01', end='2026-12-31', accn='c')
        payload.update(net_debt_source='SEC', max_fcf_age_days=1000,
                       max_shares_age_days=1000, prices=[
                           dict(date=day, price=10, currency='USD') for day in
                           ('2027-02-16', '2027-03-01', '2027-03-02')])
        result = evaluate(doc, payload)
        for observation in result['observations'][:2]:
            self.assertEqual(observation['net_debt']['component'], tag)
            self.assertIn('NET_DEBT_UNRESOLVED', observation['dcf_blockers'])
            self.assertIsNotNone(observation['quality']['score'])
            self.assertIsNone(observation['dcf'])
            self.assertIsNone(observation['screen_selected'])
        self.assertEqual(result['observations'][2]['net_debt']['value_usd'], 90)
        self.assertIsNotNone(result['observations'][2]['dcf'])
        self.assertFalse(result['paper_eligible'])
        self.assertFalse(result['point_in_time_verified'])

    def test_prior_zero_is_not_assumed_for_later_balance(self):
        doc = document()
        add_balance(doc, filed='2027-02-15', end='2026-12-31', accn='b')
        tag = UNMODELED_DEBT_TAGS[0]
        doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
            val=0, filed='2026-02-15', end='2025-12-31', form='10-K', accn='a')]}}
        self.assertEqual(net_debt(doc, '2027-02-15')['component'], tag)

    def test_aggregate_debt_tags_block_valuation_until_same_filing_zero(self):
        tags = ('DebtCurrent',
                'LongTermDebtAndFinanceLeaseObligationsCurrent',
                'LongTermDebtAndFinanceLeaseObligationsNoncurrent',
                'LongTermDebtAndCapitalLeaseObligations')
        for tag in tags:
            with self.subTest(tag=tag):
                doc, payload = inputs()
                add_balance(doc)
                rows = [dict(val=100, filed='2026-03-02', end='2025-12-31',
                             form='10-K/A', accn='b'),
                        dict(val=0, filed='2026-04-01', end='2025-12-31',
                             form='10-K/A', accn='c')]
                doc['facts']['us-gaap'][tag] = {'units': {'USD': rows}}
                add_balance(doc, filed='2026-04-01', accn='c')
                payload.update(net_debt_source='SEC', dcf_scenarios=[dict(
                    name='base', growth=.03, discount=.1, terminal_growth=.02, years=10)],
                    prices=[dict(date=day, price=10, currency='USD') for day in
                            ('2026-03-02', '2026-03-03', '2026-04-02')])
                result = evaluate(doc, payload)
                before, blocked, corrected = result['observations']
                self.assertIsNotNone(before['dcf'])
                self.assertEqual(blocked['net_debt']['component'], tag)
                self.assertIsNotNone(blocked['quality']['score'])
                self.assertIsNone(blocked['dcf'])
                self.assertIsNone(blocked['screen_selected'])
                self.assertEqual(blocked['dcf_scenarios'][0]['status'], 'BLOCKED')
                self.assertIsNotNone(corrected['dcf'])
                self.assertFalse(result['paper_eligible'])
                self.assertFalse(result['point_in_time_verified'])

    def test_sec_aapl_2026_balance_includes_published_debt_and_reconciles_aggregates(self):
        doc, payload = inputs()
        accession = '0000320193-26-000026'
        filed = '2026-11-03'
        end = '2026-09-26'
        values = {
            'LongTermDebtCurrent': 9_906_000_000,
            'LongTermDebtNoncurrent': 68_208_000_000,
            'CashAndCashEquivalentsAtCarryingValue': 36_305_000_000,
            'CommercialPaper': 1_997_000_000,
            'FinanceLeaseLiabilityCurrent': 700_000_000,
            'FinanceLeaseLiabilityNoncurrent': 756_000_000,
            # Cross-checks: they must reconcile and are never double counted.
            'LongTermDebt': 78_114_000_000,
            'FinanceLeaseLiability': 1_456_000_000,
            # Disclosed for traceability, but excluded by the documented policy.
            'OperatingLeaseLiabilityCurrent': 1_554_000_000,
            'OperatingLeaseLiabilityNoncurrent': 11_358_000_000,
        }
        for tag, value in values.items():
            doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
                val=value, filed=filed, end=end, form='10-K', accn=accession)]}}

        result = net_debt(doc, filed)
        self.assertEqual(result['status'], 'AVAILABLE')
        self.assertEqual(result['period_end'], end)
        self.assertEqual(result['accession'], accession)
        self.assertEqual(result['value_usd'], 45_262_000_000)
        self.assertEqual(result['not_reported_additional_debt_tags'], [])
        self.assertEqual(result['included_additional_debt_usd'], {
            'CommercialPaper': 1_997_000_000,
            'FinanceLeaseLiabilityCurrent': 700_000_000,
            'FinanceLeaseLiabilityNoncurrent': 756_000_000,
        })
        self.assertEqual(result['reconciled_debt_aggregates_usd'], {
            'LongTermDebt': 78_114_000_000,
            'FinanceLeaseLiability': 1_456_000_000,
        })
        self.assertIn('OperatingLeaseLiabilityCurrent',
                      result['excluded_operating_lease_tags'])
        payload.update(net_debt_source='SEC', prices=[
            dict(date=day, price=10, currency='USD')
            for day in ('2026-11-03', '2026-11-04', '2026-11-05')])
        screened = evaluate(doc, payload)
        self.assertEqual(screened['observations'][1]['net_debt']['value_usd'],
                         45_262_000_000)
        self.assertIsNotNone(screened['observations'][1]['dcf'])
        self.assertTrue(screened['research_only'])
        self.assertFalse(screened['paper_eligible'])
        self.assertFalse(screened['point_in_time_verified'])

    def test_never_reported_additional_tags_are_visible_and_not_assumed_zero(self):
        doc = document()
        add_balance(doc)
        result = net_debt(doc, '2026-02-15')
        self.assertEqual(result['status'], 'AVAILABLE')
        self.assertEqual(result['value_usd'], 90)
        self.assertEqual(result['not_reported_additional_debt_tags'],
                         list(ADDITIONAL_DEBT_TAGS))

    def test_reconciled_debt_aggregates_must_match_same_filing_components(self):
        for change in (
            {'val': 78_114_000_001},
            {'accn': '0000320193-26-000027'},
            {'filed': '2026-11-04'},
        ):
            with self.subTest(change=change):
                doc = document()
                accession = '0000320193-26-000026'
                filed = '2026-11-03'
                end = '2026-09-26'
                values = {
                    'LongTermDebtCurrent': 9_906_000_000,
                    'LongTermDebtNoncurrent': 68_208_000_000,
                    'CashAndCashEquivalentsAtCarryingValue': 36_305_000_000,
                }
                for tag, value in values.items():
                    doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
                        val=value, filed=filed, end=end, form='10-K', accn=accession)]}}
                aggregate = dict(val=78_114_000_000, filed=filed, end=end,
                                 form='10-K', accn=accession)
                aggregate.update(change)
                doc['facts']['us-gaap']['LongTermDebt'] = {'units': {'USD': [aggregate]}}
                result = net_debt(doc, filed)
                if 'filed' in change:
                    # The later filing is invisible before its filing date.
                    self.assertEqual(result['status'], 'AVAILABLE')
                    result = net_debt(doc, change['filed'])
                self.assertEqual(result['status'], 'UNRESOLVED')

    def test_unsupported_debt_facts_cannot_be_ignored_on_same_day_or_new_period(self):
        for changes in (dict(filed='2026-02-15', end='2025-12-31'),
                        dict(filed='2027-02-15', end='2026-12-31')):
            with self.subTest(changes=changes):
                doc = document()
                add_balance(doc)
                row = dict(val=30, form='8-K', accn='other', **changes)
                doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD'].append(row)
                self.assertEqual(net_debt(doc, '2027-03-01')['status'], 'UNRESOLVED')

    def test_unsupported_new_filing_blocks_debt_and_screen_until_corrected(self):
        for tag in (NET_DEBT_TAGS[0], UNMODELED_DEBT_TAGS[0]):
            with self.subTest(tag=tag):
                doc, _ = inputs()
                add_balance(doc)
                rows = doc['facts']['us-gaap'].setdefault(
                    tag, {'units': {'USD': []}})['units']['USD']
                rows.append(dict(val=0, filed='2026-03-01', end='2025-12-31',
                                 form='8-K', accn='b'))
                add_balance(doc, filed='2026-04-01', accn='c')
                if tag in UNMODELED_DEBT_TAGS:
                    rows.append(dict(val=0, filed='2026-04-01', end='2025-12-31',
                                     form='10-K/A', accn='c'))
                prices = [dict(date=day, price=10, currency='USD') for day in
                          ('2026-03-01', '2026-03-02', '2026-04-02')]
                result = screen_backtest(doc, prices, growth=.03, discount=.1,
                    terminal_growth=.02, years=10, net_debt_usd=0,
                    net_debt_source='SEC', min_quality=0, min_margin=0)
                before, blocked, corrected = result['observations']
                self.assertIsNotNone(before['dcf'])
                self.assertEqual(blocked['net_debt']['status'], 'UNRESOLVED')
                self.assertIsNotNone(blocked['quality']['score'])
                self.assertIsNone(blocked['dcf'])
                self.assertIsNone(blocked['screen_selected'])
                self.assertIsNotNone(corrected['dcf'])
                self.assertFalse(result['paper_eligible'])

    def test_bridge_evidence_tracks_filings_through_research_cli(self):
        doc, payload = inputs()
        add_balance(doc, (30, 80, 150))
        tag = UNMODELED_DEBT_TAGS[0]
        doc['facts']['us-gaap'][tag] = {'units': {'USD': [dict(
            val=0, filed='2026-02-15', end='2025-12-31', form='10-K', accn='a')]}}
        add_balance(doc, (40, 100, 20), filed='2026-04-01', accn='b')
        doc['facts']['us-gaap'][tag]['units']['USD'].append(dict(
            val=0, filed='2026-04-01', end='2025-12-31', form='10-K/A', accn='b'))
        payload.update(net_debt_source='SEC', prices=[
            dict(date=day, price=10, currency='USD') for day in
            ('2026-03-01', '2026-04-01', '2026-04-02')])
        result = evaluate(doc, payload)
        before, same_day, after = result['observations']
        for observation, expected, accession in ((before, (30, 80, 150), 'a'),
                                                  (same_day, (30, 80, 150), 'a'),
                                                  (after, (40, 100, 20), 'b')):
            debt = observation['net_debt']
            self.assertEqual(debt['components_usd'], dict(zip(NET_DEBT_TAGS, expected)))
            self.assertEqual(debt['reported_zero_unmodeled_components'], [tag])
            self.assertEqual(debt['accession'], accession)
            self.assertEqual(debt['value_usd'], expected[0] + expected[1] - expected[2])
            self.assertAlmostEqual(observation['dcf']['equity_value'],
                                   observation['dcf']['enterprise_value'] - debt['value_usd'])
        self.assertTrue(result['research_only'])
        self.assertFalse(result['paper_eligible'])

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

    def test_duration_balance_fact_suspends_dcf_until_corrected(self):
        doc = document()
        add_balance(doc)
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], filed='2026-03-01', accn='b', start='2025-01-01'))
        self.assertEqual(net_debt(doc, '2026-02-28')['value_usd'], 90)
        self.assertEqual(net_debt(doc, '2026-03-01')['status'], 'UNRESOLVED')
        add_balance(doc, filed='2026-03-03', accn='c')
        prices = [{'date': day, 'price': 10, 'currency': 'USD'} for day in
                  ('2026-03-01', '2026-03-02', '2026-03-04')]
        result = backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                          years=10, net_debt_usd=0, net_debt_source='SEC')
        first, invalid, corrected = result['observations']
        self.assertIsNotNone(first['dcf'])
        self.assertEqual(invalid['net_debt']['status'], 'UNRESOLVED')
        self.assertIsNone(invalid['dcf'])
        self.assertEqual(corrected['net_debt']['status'], 'AVAILABLE')
        self.assertIsNotNone(corrected['dcf'])
        self.assertTrue(result['research_only'])
        self.assertFalse(result['paper_eligible'])
        screened = screen_backtest(doc, prices, growth=.03, discount=.1,
                                   terminal_growth=.02, years=10, net_debt_usd=0,
                                   net_debt_source='SEC', min_quality=0, min_margin=0)
        self.assertIsNone(screened['observations'][1]['screen_selected'])

    def test_newer_duration_only_balance_does_not_fall_back(self):
        doc = document()
        add_balance(doc)
        rows = doc['facts']['us-gaap'][NET_DEBT_TAGS[0]]['units']['USD']
        rows.append(dict(rows[0], end='2026-12-31', filed='2027-02-15',
                         accn='b', start='2026-01-01'))
        self.assertEqual(net_debt(doc, '2027-02-15'),
                         {'status': 'UNRESOLVED', 'period_end': '2026-12-31'})

    def test_unmodeled_debt_blocks_screen_after_filing_and_recovers(self):
        doc, payload = inputs()
        add_balance(doc)
        for tag in UNMODELED_DEBT_TAGS:
            with self.subTest(tag=tag):
                entries = doc['facts']['us-gaap'].setdefault(tag, {'units': {'USD': []}})['units']['USD']
                entries[:] = [dict(val=15, filed='2026-03-01', end='2025-12-31', form='10-K/A', accn='b')]
                self.assertEqual(net_debt(doc, '2026-02-28')['value_usd'], 90)
                self.assertEqual(net_debt(doc, '2026-03-01')['reason'], 'UNMODELED_DEBT_COMPONENT')
                add_balance(doc, filed='2026-04-01', accn='c')
                entries.append(dict(entries[0], val=0, filed='2026-04-01', accn='c'))
                prices = [dict(date=day, price=10, currency='USD') for day in
                          ('2026-03-01', '2026-03-02', '2026-04-02')]
                result = screen_backtest(doc, prices, growth=.03, discount=.1,
                    terminal_growth=.02, years=10, net_debt_usd=0,
                    net_debt_source='SEC', min_quality=0, min_margin=0)
                before, blocked, corrected = result['observations']
                self.assertIsNotNone(before['dcf'])
                self.assertIsNotNone(blocked['quality']['score'])
                self.assertIsNone(blocked['dcf'])
                self.assertIsNone(blocked['screen_selected'])
                self.assertEqual(blocked['net_debt']['component'], tag)
                self.assertIsNotNone(corrected['dcf'])
                self.assertFalse(result['paper_eligible'])
                entries.clear()
                for debt_tag in NET_DEBT_TAGS:
                    rows = doc['facts']['us-gaap'][debt_tag]['units']['USD']
                    rows[:] = [row for row in rows if row['accn'] != 'c']

    def test_unmodeled_debt_zero_requires_matching_filing_and_new_period_blocks(self):
        for change in (dict(val=0, accn='other'), dict(val=None),
                       dict(val=0, start='2025-01-01'),
                       dict(val=0, end='2026-12-31', filed='2027-02-15')):
            with self.subTest(change=change):
                doc = document()
                add_balance(doc)
                row = dict(val=0, end='2025-12-31', filed='2026-02-15', form='10-K', accn='a')
                row.update(change)
                doc['facts']['us-gaap'][UNMODELED_DEBT_TAGS[0]] = {'units': {'USD': [row]}}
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
