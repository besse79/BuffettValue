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
        rows = [dict(period_start=f'{year}-01-01', period_end=f'{year}-12-31', free_cash_flow_usd=value)
                for year, value in zip(range(2021, 2026), [1, 2, -1, 4, 5])]
        self.assertEqual(quality_score(rows)['score'], 5)
        self.assertIsNone(quality_score(rows[:-1])['score'])
        missing_start = [dict(row) for row in rows]
        del missing_start[2]['period_start']
        self.assertEqual(quality_score(missing_start)['reason'], 'NONCONSECUTIVE_HISTORY')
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


class ScreenBacktestTests(unittest.TestCase):
    def test_malformed_annual_revision_blocks_until_correction_is_available(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        for tag in ("NetCashProvidedByUsedInOperatingActivities",
                    "PaymentsToAcquirePropertyPlantAndEquipment"):
            for start in (None, "not-a-date"):
                with self.subTest(tag=tag, start=start):
                    doc = document()
                    for year in range(2021, 2025):
                        for item, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                                            ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                            doc["facts"]["us-gaap"][item]["units"]["USD"].append(
                                fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
                    rows = doc["facts"]["us-gaap"][tag]["units"]["USD"]
                    bad = fact(100, "2026-04-01")
                    if start is None:
                        del bad["start"]
                    else:
                        bad["start"] = start
                    rows.append(bad)
                    prices = [{"date": day, "price": 10, "currency": "USD"} for day in
                              ("2026-04-01", "2026-04-02", "2026-08-15", "2026-08-16")]
                    result = screen_backtest(doc, prices, growth=.03, discount=.10,
                        terminal_growth=.02, years=10, net_debt_usd=0,
                        min_quality=5, min_margin=.2)
                    before, blocked, same_day, corrected = result["observations"]
                    self.assertTrue(before["screen_selected"])
                    for row in (blocked, same_day):
                        self.assertEqual(row["freshness"]["fcf_status"], "UNRESOLVED")
                        self.assertIsNone(row["quality"]["score"])
                        self.assertIsNone(row["dcf"])
                        self.assertIsNone(row["screen_selected"])
                    self.assertTrue(corrected["screen_selected"])
                    self.assertFalse(result["paper_eligible"])

    def test_screen_uses_only_information_available_before_each_date(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        prices = [{"date": "2026-02-15", "price": 10, "currency": "USD"},
                  {"date": "2026-03-01", "price": 10, "currency": "USD"},
                  {"date": "2026-09-01", "price": 12, "currency": "USD"}]
        result = screen_backtest(doc, prices, growth=.03, discount=.10,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=5, min_margin=.2)
        first, second, last = result["observations"]
        self.assertIsNone(first["screen_selected"])
        self.assertTrue(second["screen_selected"])
        self.assertTrue(last["screen_selected"])
        self.assertEqual(result["screen"]["selected_intervals"], 1)
        self.assertAlmostEqual(result["screen"]["mean_next_price_return"], .2)
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["point_in_time_verified"])
        rejected = screen_backtest(doc, prices, growth=.03, discount=.10,
                                   terminal_growth=.02, years=10, net_debt_usd=0,
                                   min_quality=6, min_margin=.2)
        self.assertFalse(rejected["observations"][1]["screen_selected"])
        self.assertEqual(rejected["screen"]["selected_intervals"], 0)
        self.assertIsNone(rejected["screen"]["mean_next_price_return"])

    def test_no_selected_intervals_and_invalid_thresholds(self):
        from buffettvalue.research import screen_backtest
        prices = [{"date": "2025-01-01", "price": 1, "currency": "USD"},
                  {"date": "2025-02-01", "price": 2, "currency": "USD"}]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10,
                    net_debt_usd=0, min_quality=5, min_margin=.2)
        result = screen_backtest({}, prices, **args)
        self.assertEqual(result["screen"]["selected_intervals"], 0)
        self.assertIsNone(result["screen"]["mean_next_price_return"])
        for change in (dict(min_quality=True), dict(min_quality=7),
                       dict(min_margin=float('nan')), dict(min_margin=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                screen_backtest({}, prices, **dict(args, **change))

class FreshnessTests(unittest.TestCase):
    def test_expired_fundamentals_do_not_produce_screen_decisions(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        prices = [{"date": "2026-03-01", "price": 10, "currency": "USD"},
                  {"date": "2027-07-05", "price": 12, "currency": "USD"},
                  {"date": "2027-07-06", "price": 13, "currency": "USD"}]
        result = screen_backtest(doc, prices, growth=.03, discount=.1,
                                 terminal_growth=.02, years=10, net_debt_usd=0,
                                 min_quality=5, min_margin=.2)
        first, boundary, expired = result["observations"]
        self.assertTrue(first["screen_selected"])
        self.assertEqual(boundary["freshness"]["fcf_age_days"], 551)
        self.assertEqual(boundary["freshness"]["fcf_status"], "STALE")
        self.assertEqual(expired["quality"]["reason"], "STALE_FCF")
        self.assertIsNone(expired["dcf"])
        self.assertIsNone(expired["screen_selected"])
        self.assertEqual(result["screen"]["selected_intervals"], 1)

    def test_independent_limits_and_inclusive_boundary(self):
        prices = [{"date": "2026-03-01", "price": 10, "currency": "USD"},
                  {"date": "2026-03-02", "price": 11, "currency": "USD"}]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10, net_debt_usd=0)
        result = backtest(document(), prices, max_fcf_age_days=60, max_shares_age_days=59, **args)
        first = result["observations"][0]
        self.assertEqual(first["freshness"]["fcf_age_days"], 60)
        self.assertEqual(first["freshness"]["fcf_status"], "FRESH")
        self.assertEqual(first["freshness"]["shares_status"], "STALE")
        self.assertIsNone(first["dcf"])
        self.assertEqual(result["observations"][1]["freshness"]["fcf_status"], "STALE")
        for invalid in (-1, True, 1.5):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                backtest({}, prices, max_fcf_age_days=invalid, **args)

class PartialOverlapScreenTests(unittest.TestCase):
    def test_conflicting_competing_period_blocks_valuation_after_filing(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        rows = doc["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        rows.extend([fact(110, "2026-04-01", start="2025-01-02"),
                     fact(120, "2026-04-01", start="2025-01-02")])
        prices = [{"date": day, "price": 10, "currency": "USD"}
                  for day in ("2026-03-01", "2026-04-01", "2026-04-02")]
        result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=0, min_quality=5, min_margin=.2)
        first, filing_day, after = result["observations"]
        self.assertTrue(first["screen_selected"])
        self.assertTrue(filing_day["screen_selected"])
        self.assertEqual(after["annual_fcf"][-1]["year"], 2024)
        self.assertIsNone(after["quality"]["score"])
        self.assertIsNone(after["screen_selected"])
        self.assertFalse(result["paper_eligible"])

    def test_partial_competing_period_blocks_screen_after_filing(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        doc["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].append(
            fact(110, "2026-04-01", start="2025-01-02"))
        prices = [{"date": day, "price": 10, "currency": "USD"}
                  for day in ("2026-03-01", "2026-04-01", "2026-04-02")]
        result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=0, min_quality=5, min_margin=.2)
        first, filing_day, after = result["observations"]
        self.assertTrue(first["screen_selected"])
        self.assertTrue(filing_day["screen_selected"])
        self.assertEqual(after["annual_fcf"][-1]["year"], 2024)
        self.assertIsNone(after["quality"]["score"])
        self.assertIsNone(after["screen_selected"])
        self.assertEqual(result["screen"]["selected_intervals"], 2)
        self.assertFalse(result["paper_eligible"])

class FilingPairingTests(unittest.TestCase):
    def test_partial_amendment_cannot_create_synthetic_fcf_or_screen(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    dict(fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"), accn=f"filing-{year}"))
        op = doc["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        cap = doc["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]
        op[:] = [dict(op[0], accn="original"), dict(op[1], accn="amendment"), *op[2:]]
        cap[:] = [dict(cap[0], accn="original"), *cap[2:]]
        prices = [{"date": day, "price": 10, "currency": "USD"}
                  for day in ("2026-03-01", "2026-08-15", "2026-08-16")]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10,
                    net_debt_usd=0, min_quality=5, min_margin=.2)
        result = screen_backtest(doc, prices, **args)
        self.assertTrue(result["observations"][0]["screen_selected"])
        self.assertTrue(result["observations"][1]["screen_selected"])
        self.assertEqual(result["observations"][2]["annual_fcf"][-1]["year"], 2024)
        self.assertIsNone(result["observations"][2]["screen_selected"])
        cap.append(dict(fact(99, "2026-08-15"), accn="amendment"))
        result = screen_backtest(doc, prices, **args)
        self.assertEqual(result["observations"][2]["annual_fcf"][-1]["free_cash_flow_usd"], 900)
        self.assertTrue(result["observations"][2]["screen_selected"])
        self.assertFalse(result["paper_eligible"])

class UnresolvedLatestFcfTests(unittest.TestCase):
    def test_negative_capex_revision_blocks_screen_after_filing(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc['facts']['us-gaap'][tag]['units']['USD'].append(
                    fact(value, f'{year+1}-02-15', end=f'{year}-12-31', start=f'{year}-01-01'))
        cap = doc['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD']
        cap.append(fact(-5, '2026-04-01'))
        prices = [dict(date=day, price=10, currency='USD') for day in
                  ('2026-03-01', '2026-04-01', '2026-04-02')]
        result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=0, min_quality=5, min_margin=.2)
        self.assertTrue(result['observations'][1]['screen_selected'])
        after = result['observations'][2]
        self.assertEqual(after['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertIsNone(after['quality']['score'])
        self.assertIsNone(after['dcf'])
        self.assertIsNone(after['screen_selected'])
        self.assertFalse(result['paper_eligible'])

    def test_partial_latest_filing_blocks_old_history_until_completed(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares'] = [
            {'val': 10, 'filed': '2025-02-15', 'end': '2024-12-31'}]
        op = doc['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        cap = doc['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD']
        op[:] = []
        cap[:] = []
        for year in range(2020, 2025):
            for rows, value in ((op, 100), (cap, 20)):
                rows.append(dict(fact(value, f'{year+1}-02-15', end=f'{year}-12-31',
                                      start=f'{year}-01-01'), accn=str(year)))
        op.append(dict(fact(200, '2026-02-15'), accn='2025'))
        prices = [dict(date=day, price=10, currency='USD') for day in
                  ('2026-02-15', '2026-02-16', '2026-03-01')]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10,
                    net_debt_usd=0, min_quality=5, min_margin=.2,
                    max_fcf_age_days=550)
        result = screen_backtest(doc, prices, **args)
        before, after, _ = result['observations']
        self.assertTrue(before['screen_selected'])
        self.assertEqual(after['freshness']['fcf_status'], 'UNRESOLVED')
        self.assertEqual(after['quality']['reason'], 'UNRESOLVED_FCF')
        self.assertIsNone(after['dcf'])
        self.assertIsNone(after['screen_selected'])
        self.assertEqual(after['annual_fcf'][-1]['year'], 2024)
        op.append(dict(fact(200, '2026-02-20'), accn='2025-amended'))
        cap.append(dict(fact(20, '2026-02-20'), accn='2025-amended'))
        completed = screen_backtest(doc, prices, **args)['observations'][2]
        self.assertEqual(completed['freshness']['fcf_status'], 'FRESH')
        self.assertEqual(completed['annual_fcf'][-1]['free_cash_flow_usd'], 180)
        self.assertTrue(completed['screen_selected'])
        self.assertFalse(result['paper_eligible'])

class ShareRevisionRegressionTests(unittest.TestCase):
    def test_invalid_latest_shares_suspend_valuation_until_corrected(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        for bad_value in (0, -1):
            with self.subTest(bad_value=bad_value):
                doc = document()
                for year in range(2021, 2025):
                    for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                                       ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                        doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                            fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
                shares = doc["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
                shares[:] = [shares[0], {"val": bad_value, "filed": "2026-04-01", "end": "2025-12-31"},
                             {"val": 12, "filed": "2026-05-01", "end": "2025-12-31"}]
                prices = [{"date": day, "price": 10, "currency": "USD"} for day in
                          ("2026-03-01", "2026-04-01", "2026-04-02", "2026-05-02")]
                result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                         years=10, net_debt_usd=0, min_quality=5, min_margin=.2)
                before, filing_day, invalid, corrected = result["observations"]
                self.assertTrue(before["screen_selected"])
                self.assertTrue(filing_day["screen_selected"])
                self.assertEqual(invalid["freshness"]["shares_status"], "UNRESOLVED")
                self.assertIsNone(invalid["shares"])
                self.assertIsNone(invalid["dcf"])
                self.assertIsNone(invalid["screen_selected"])
                self.assertEqual(corrected["shares"]["value"], 12)
                self.assertTrue(corrected["screen_selected"])
                self.assertFalse(result["paper_eligible"])

class InvalidNumericRevisionTests(unittest.TestCase):
    def test_invalid_revisions_suspend_and_corrections_restore_research(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        for tag in ("NetCashProvidedByUsedInOperatingActivities",
                    "PaymentsToAcquirePropertyPlantAndEquipment", "shares"):
            for invalid in (None, True, "100", float("nan"), 10 ** 400):
                with self.subTest(tag=tag, invalid=str(invalid)):
                    doc = document()
                    for year in range(2021, 2025):
                        for name, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                                            ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                            doc["facts"]["us-gaap"][name]["units"]["USD"].append(
                                fact(value, f"{year+1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
                    if tag == "shares":
                        rows = doc["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
                        rows.extend([dict(val=invalid, filed="2026-04-01", end="2025-12-31"),
                                     dict(val=10, filed="2026-05-01", end="2025-12-31")])
                    else:
                        rows = doc["facts"]["us-gaap"][tag]["units"]["USD"]
                        rows.extend([fact(invalid, "2026-04-01"), fact(100 if tag.startswith("Net") else 20, "2026-05-01")])
                        other = ("PaymentsToAcquirePropertyPlantAndEquipment" if tag.startswith("Net")
                                 else "NetCashProvidedByUsedInOperatingActivities")
                        doc["facts"]["us-gaap"][other]["units"]["USD"].append(
                            fact(20 if tag.startswith("Net") else 100, "2026-05-01"))
                    prices = [dict(date=day, price=10, currency="USD") for day in
                              ("2026-03-01", "2026-04-01", "2026-04-02", "2026-05-02")]
                    result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                             years=10, net_debt_usd=0, min_quality=5, min_margin=.2)
                    before, filing, bad, corrected = result["observations"]
                    self.assertTrue(before["screen_selected"])
                    self.assertTrue(filing["screen_selected"])
                    self.assertEqual(bad["freshness"]["shares_status" if tag == "shares" else "fcf_status"], "UNRESOLVED")
                    self.assertIsNone(bad["dcf"])
                    self.assertIsNone(bad["screen_selected"])
                    self.assertTrue(corrected["screen_selected"])
                    self.assertFalse(result["paper_eligible"])

class DatedDebtTests(unittest.TestCase):
    def test_debt_availability_controls_valuation_and_screen(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year+1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        prices = [dict(date=day, price=10, currency="USD") for day in
                  ("2026-03-01", "2026-03-02", "2026-04-01", "2026-04-02")]
        history = [dict(available_date="2026-03-01", net_debt_usd=0, currency="USD"),
                   dict(available_date="2026-04-01", net_debt_usd=100, currency="USD")]
        result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=999, min_quality=5, min_margin=.2,
                                 net_debt_history=history)
        missing, first, filing, revised = result["observations"]
        self.assertEqual(missing["net_debt"]["status"], "MISSING")
        self.assertIsNone(missing["dcf"])
        self.assertIsNone(missing["screen_selected"])
        self.assertTrue(first["screen_selected"])
        self.assertEqual(filing["net_debt"]["value_usd"], 0)
        self.assertEqual(revised["net_debt"]["value_usd"], 100)
        self.assertAlmostEqual(first["dcf"]["intrinsic_per_share"] -
                               revised["dcf"]["intrinsic_per_share"], 10)
        self.assertFalse(result["paper_eligible"])

    def test_invalid_and_empty_debt_history(self):
        prices = [dict(date=day, price=10, currency="USD") for day in ("2026-03-01", "2026-03-02")]
        args = dict(growth=.03, discount=.1, terminal_growth=.02, years=10, net_debt_usd=0)
        base = dict(available_date="2026-02-01", net_debt_usd=0, currency="USD")
        for history in (None, [], [base]):
            result = backtest(document(), prices, net_debt_history=history, **args)
            if history == []:
                self.assertIsNone(result["observations"][0]["dcf"])
            else:
                self.assertIsNotNone(result["observations"][0]["dcf"])
        for history in ([dict(base, currency="EUR")], [dict(base, net_debt_usd=True)],
                        [dict(base, net_debt_usd=float("nan"))], [base, base], [{}], "invalid"):
            with self.subTest(history=history), self.assertRaises(ValueError):
                backtest(document(), prices, net_debt_history=history, **args)

class NonOverlappingResearchTests(unittest.TestCase):
    def test_forward_windows_coverage_and_matched_benchmark(self):
        from buffettvalue.research import screen_backtest
        from test_sec import fact
        doc = document()
        for year in range(2021, 2025):
            for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
                doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
        prices = [dict(date=day, price=price, currency="USD") for day, price in
                  (("2026-02-15", 10), ("2026-03-01", 10), ("2026-03-11", 11),
                   ("2026-03-21", 12), ("2026-03-31", 15), ("2026-04-10", 16))]
        benchmark = [dict(date=day, price=price, currency="USD") for day, price in
                     (("2026-03-01", 100), ("2026-03-21", 110))]
        result = screen_backtest(doc, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=0, min_quality=5, min_margin=.2,
                                 forward_days=20, max_forward_delay_days=0,
                                 benchmark_prices=benchmark)
        screen = result["screen"]
        self.assertEqual(screen["coverage"], {"observations": 6, "selected": 5,
                                             "rejected": 0, "undecidable": 1,
                                             "selected_without_return": 2})
        self.assertEqual(screen["selected_intervals"], 3)
        independent = screen["non_overlapping"]
        self.assertEqual(independent["selected_intervals"], 2)
        self.assertEqual(independent["skipped_overlapping_intervals"], 1)
        self.assertAlmostEqual(independent["mean_return"], ((12 / 10 - 1) + (16 / 12 - 1)) / 2)
        self.assertEqual(independent["benchmark"]["matched_selected_intervals"], 1)
        self.assertEqual(independent["benchmark"]["selected_intervals_without_benchmark"], 1)
        self.assertAlmostEqual(independent["benchmark"]["mean_excess_return"], .1)
        self.assertFalse(result["paper_eligible"])

    def test_no_decisions_have_empty_non_overlapping_summary(self):
        from buffettvalue.research import screen_backtest
        prices = [dict(date=day, price=10, currency="USD") for day in
                  ("2026-03-01", "2026-03-02")]
        result = screen_backtest({}, prices, growth=.03, discount=.1, terminal_growth=.02,
                                 years=10, net_debt_usd=0, min_quality=5, min_margin=.2,
                                 benchmark_prices=[])
        self.assertEqual(result["screen"]["coverage"]["undecidable"], 2)
        self.assertIsNone(result["screen"]["non_overlapping"]["mean_return"])
        self.assertIsNone(result["screen"]["non_overlapping"]["benchmark"]["mean_excess_return"])
