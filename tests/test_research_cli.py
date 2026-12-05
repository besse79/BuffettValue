import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from buffettvalue.research_cli import evaluate
from test_sec import document, fact

ROOT = Path(__file__).resolve().parents[1]


def inputs():
    doc = document()
    for year in range(2021, 2025):
        for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 100),
                           ("PaymentsToAcquirePropertyPlantAndEquipment", 20)):
            doc["facts"]["us-gaap"][tag]["units"]["USD"].append(
                fact(value, f"{year + 1}-02-15", end=f"{year}-12-31", start=f"{year}-01-01"))
    payload = {"prices": [{"date": "2026-02-15", "price": 10, "currency": "USD"},
                          {"date": "2026-03-01", "price": 10, "currency": "USD"},
                          {"date": "2026-09-01", "price": 12, "currency": "USD"}],
               "growth": .03, "discount": .1, "terminal_growth": .02, "years": 10,
               "net_debt_usd": 0, "min_quality": 5, "min_margin": .2}
    return doc, payload


class ResearchCLITests(unittest.TestCase):
    def test_unidentified_duplicates_cannot_restore_screen_until_matching_filing(self):
        doc, payload = inputs()
        for tag, accession in (("NetCashProvidedByUsedInOperatingActivities", "a"),
                               ("PaymentsToAcquirePropertyPlantAndEquipment", "b")):
            rows = doc["facts"]["us-gaap"][tag]["units"]["USD"]
            initial = rows[0]
            rows[:] = [row for row in rows if row is not initial]
            rows.extend([dict(initial, accn=accession), dict(initial)])
        rows = evaluate(doc, payload)["observations"]
        self.assertEqual(rows[1]["freshness"]["fcf_status"], "UNRESOLVED")
        self.assertIsNone(rows[1]["quality"]["score"])
        self.assertIsNone(rows[1]["dcf"])
        self.assertIsNone(rows[1]["screen_selected"])
        self.assertTrue(rows[2]["screen_selected"])

    def test_end_to_end(self):
        doc, payload = inputs()
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            facts = Path(directory) / "facts.json"
            config = Path(directory) / "input.json"
            facts.write_text(json.dumps(doc), encoding="utf-8")
            config.write_text(json.dumps(payload), encoding="utf-8")
            command = [sys.executable, "-m", "buffettvalue.research_cli", "--company-facts", str(facts), "--input", str(config)]
            run = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            first, second, last = result["observations"]
            self.assertIsNone(first["screen_selected"])
            self.assertEqual(second["annual_fcf"][-1]["free_cash_flow_usd"], 80)
            self.assertEqual(second["quality"]["score"], 5)
            valuation = second["dcf"]
            self.assertAlmostEqual(valuation["terminal_share_of_enterprise_value"],
                                   valuation["terminal_present_value"] / valuation["enterprise_value"])
            self.assertTrue(second["screen_selected"])
            self.assertEqual(last["annual_fcf"][-1]["free_cash_flow_usd"], 900)
            self.assertAlmostEqual(result["screen"]["mean_next_price_return"], .2)
            self.assertFalse(result["paper_eligible"])
            self.assertFalse(result["point_in_time_verified"])
            config.write_text('{"prices": []}', encoding="utf-8")
            failed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(failed.returncode, 2)
            self.assertEqual(failed.stdout, "")
            self.assertIn("RESEARCH_ERROR", failed.stderr)

    def test_rejects_extra_and_missing_assumptions(self):
        doc, payload = inputs()
        for bad in ({**payload, "paper_eligible": True},
                    {key: value for key, value in payload.items() if key != "net_debt_usd"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                evaluate(doc, bad)

    def test_dated_debt_freshness_controls_screen_and_recovers(self):
        doc, payload = inputs()
        payload["prices"] = [dict(date=day, price=10, currency="USD") for day in
                             ("2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04")]
        payload["net_debt_history"] = [
            dict(available_date="2026-02-28", net_debt_usd=0, currency="USD"),
            dict(available_date="2026-03-03", net_debt_usd=0, currency="USD")]
        payload["max_net_debt_age_days"] = 2
        rows = evaluate(doc, payload)["observations"]
        self.assertEqual([r["net_debt"]["status"] for r in rows],
                         ["AVAILABLE", "AVAILABLE", "STALE", "AVAILABLE"])
        self.assertEqual([r["net_debt"]["age_days"] for r in rows], [1, 2, 3, 1])
        self.assertTrue(rows[1]["screen_selected"])
        self.assertIsNone(rows[2]["dcf"])
        self.assertIsNone(rows[2]["screen_selected"])
        self.assertTrue(rows[3]["screen_selected"])
        for limit in (-1, True, 1.5, "2"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                evaluate(doc, {**payload, "max_net_debt_age_days": limit})
        with self.assertRaises(ValueError):
            evaluate(doc, {**inputs()[1], "max_net_debt_age_days": 2})

    def test_optional_freshness_limits_are_forwarded(self):
        doc, payload = inputs()
        result = evaluate(doc, {**payload, "max_fcf_age_days": 0})
        self.assertEqual(result["observations"][1]["freshness"]["fcf_status"], "STALE")
        self.assertIsNone(result["observations"][1]["screen_selected"])


class ForwardHorizonTests(unittest.TestCase):
    def test_forward_horizon_uses_first_price_within_delay_and_reports_censoring(self):
        doc, payload = inputs()
        payload["prices"] = [dict(date=day, price=price, currency="USD") for day, price in
                             [("2026-03-01", 10), ("2026-03-11", 11),
                              ("2026-03-13", 12), ("2026-03-25", 15)]]
        result = evaluate(doc, {**payload, "forward_days": 10, "max_forward_delay_days": 2})
        rows = result["observations"]
        self.assertEqual(rows[0]["forward_date"], "2026-03-11")
        self.assertAlmostEqual(rows[0]["forward_return"], .1)
        self.assertEqual(rows[1]["forward_date"], None)  # 4 days after target
        self.assertEqual(rows[2]["forward_date"], "2026-03-25")  # boundary
        self.assertIsNone(rows[3]["forward_return"])
        self.assertEqual(result["screen"]["selected_intervals"], 2)
        self.assertEqual(result["screen"]["selected_without_forward_return"], 2)
        self.assertAlmostEqual(result["screen"]["mean_forward_return"], .175)
        self.assertIsNone(result["screen"]["mean_next_price_return"])
        self.assertFalse(result["paper_eligible"])

    def test_future_prices_do_not_change_screen_selection(self):
        doc, payload = inputs()
        options = {"forward_days": 180, "max_forward_delay_days": 10}
        before = evaluate(doc, {**payload, **options})
        changed = dict(payload, prices=[*payload["prices"][:-1],
                                       dict(payload["prices"][-1], price=120)])
        after = evaluate(doc, {**changed, **options})
        self.assertEqual(before["observations"][1]["screen_selected"],
                         after["observations"][1]["screen_selected"])
        self.assertNotEqual(before["observations"][1]["forward_return"],
                            after["observations"][1]["forward_return"])

    def test_invalid_horizon_rejected(self):
        doc, payload = inputs()
        for options in ({"forward_days": 10}, {"max_forward_delay_days": 2},
                        {"forward_days": 0, "max_forward_delay_days": 0},
                        {"forward_days": True, "max_forward_delay_days": 0},
                        {"forward_days": 10, "max_forward_delay_days": -1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                evaluate(doc, {**payload, **options})


class BenchmarkTests(unittest.TestCase):
    def test_matched_intervals_and_missing_benchmark_are_reported(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=day, price=price, currency='USD') for day, price in
                             [('2026-03-01', 10), ('2026-03-11', 12),
                              ('2026-03-21', 15), ('2026-03-31', 18)]]
        benchmark = [dict(date=day, price=price, currency='USD') for day, price in
                     [('2026-03-01', 100), ('2026-03-11', 110), ('2026-03-31', 120)]]
        result = evaluate(doc, {**payload, 'benchmark_prices': benchmark})
        stats = result['screen']['benchmark']
        self.assertEqual(stats['matched_selected_intervals'], 1)
        self.assertEqual(stats['selected_intervals_without_benchmark'], 2)
        self.assertAlmostEqual(stats['mean_asset_return'], .2)
        self.assertAlmostEqual(stats['mean_benchmark_return'], .1)
        self.assertAlmostEqual(stats['mean_excess_return'], .1)
        self.assertIsNone(result['observations'][1]['benchmark_return'])
        self.assertTrue(result['observations'][1]['screen_selected'])
        self.assertFalse(result['paper_eligible'])

    def test_forward_horizon_matches_asset_endpoint_not_benchmark_calendar(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=day, price=price, currency='USD') for day, price in
                             [('2026-03-01', 10), ('2026-03-12', 12), ('2026-03-25', 15)]]
        benchmark = [dict(date=day, price=price, currency='USD') for day, price in
                     [('2026-03-01', 100), ('2026-03-11', 105), ('2026-03-12', 110)]]
        result = evaluate(doc, {**payload, 'benchmark_prices': benchmark,
                                'forward_days': 10, 'max_forward_delay_days': 2})
        self.assertEqual(result['observations'][0]['forward_date'], '2026-03-12')
        self.assertAlmostEqual(result['observations'][0]['benchmark_return'], .1)
        self.assertEqual(result['screen']['benchmark']['matched_selected_intervals'], 1)
        self.assertEqual(result['screen']['selected_without_forward_return'], 2)

    def test_invalid_benchmark_and_empty_coverage(self):
        doc, payload = inputs()
        for benchmark in ('bad', [dict(date='2026-03-01', price=1, currency='EUR')],
                          [dict(date='2026-03-01', price=True, currency='USD')],
                          [dict(date='2026-03-01', price=1, currency='USD')] * 2):
            with self.subTest(benchmark=benchmark), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'benchmark_prices': benchmark})
        result = evaluate(doc, {**payload, 'benchmark_prices': []})
        self.assertEqual(result['screen']['benchmark']['matched_selected_intervals'], 0)
        self.assertIsNone(result['screen']['benchmark']['mean_excess_return'])

class DatedDebtCLITests(unittest.TestCase):
    def test_evaluate_forwards_dated_debt(self):
        from buffettvalue.research_cli import evaluate
        from test_sec import document
        payload = dict(prices=[dict(date=day, price=10, currency="USD") for day in
                               ("2026-03-01", "2026-03-02")],
                       growth=.03, discount=.1, terminal_growth=.02, years=10,
                       net_debt_usd=0, min_quality=5, min_margin=.2,
                       net_debt_history=[dict(available_date="2026-03-01",
                                              net_debt_usd=20, currency="USD")])
        first, second = evaluate(document(), payload)["observations"]
        self.assertIsNone(first["dcf"])
        self.assertEqual(second["net_debt"]["value_usd"], 20)
        self.assertIsNotNone(second["dcf"])
