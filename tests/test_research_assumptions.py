import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class DatedAssumptionsTests(unittest.TestCase):
    def test_cutoff_screen_and_revision(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-01', '2026-03-02', '2026-03-03', '2026-03-04')]
        payload['assumptions_history'] = [
            dict(available_date='2026-03-01', growth=.03, discount=.1, terminal_growth=.02, years=10),
            dict(available_date='2026-03-03', growth=.03, discount=.8, terminal_growth=.02, years=10),
        ]
        result = evaluate(doc, payload)
        rows = result['observations']
        self.assertEqual([r['dcf_assumptions']['status'] for r in rows],
                         ['MISSING', 'AVAILABLE', 'AVAILABLE', 'AVAILABLE'])
        self.assertEqual([r['screen_selected'] for r in rows], [None, True, True, False])
        self.assertEqual(rows[2]['dcf_assumptions']['available_date'], '2026-03-01')
        self.assertEqual(rows[3]['dcf_assumptions']['available_date'], '2026-03-03')
        self.assertFalse(result['point_in_time_verified'])
        self.assertFalse(result['paper_eligible'])

    def test_empty_history_never_falls_back_to_fixed_assumptions(self):
        doc, payload = inputs()
        payload['assumptions_history'] = []
        rows = evaluate(doc, payload)['observations']
        self.assertTrue(all(r['dcf'] is None and r['screen_selected'] is None for r in rows))

    def test_invalid_history_rejected_even_without_usable_fundamentals(self):
        doc, payload = inputs()
        valid = dict(available_date='2026-03-01', growth=.03, discount=.1, terminal_growth=.02, years=10)
        for history in (None, [valid, valid], [dict(valid, discount=.02)],
                        [dict(valid, years=True)], [dict(valid, extra=1)],
                        [dict(valid, growth=float('nan'))], 'bad'):
            if history is None:
                continue
            with self.subTest(history=history), self.assertRaises(ValueError):
                evaluate({}, {**payload, 'assumptions_history': history})

    def test_omitted_history_preserves_existing_behavior(self):
        doc, payload = inputs()
        rows = evaluate(doc, payload)['observations']
        self.assertNotIn('dcf_assumptions', rows[1])
        self.assertTrue(rows[1]['screen_selected'])

class AssumptionFreshnessTests(unittest.TestCase):
    def test_inclusive_limit_staleness_and_later_revision(self):
        doc, payload = inputs()
        payload['prices'] = [dict(date=day, price=10, currency='USD') for day in
                             ('2026-03-01', '2026-03-02', '2026-03-03', '2026-03-04', '2026-03-05')]
        assumption = dict(growth=.03, discount=.1, terminal_growth=.02, years=10)
        payload['assumptions_history'] = [dict(available_date='2026-03-01', **assumption),
                                          dict(available_date='2026-03-04', **assumption)]
        payload['max_assumptions_age_days'] = 1
        result = evaluate(doc, payload)
        rows = result['observations']
        self.assertEqual([r['dcf_assumptions']['status'] for r in rows],
                         ['MISSING', 'AVAILABLE', 'STALE', 'STALE', 'AVAILABLE'])
        self.assertEqual([r['dcf_assumptions']['age_days'] for r in rows], [None, 1, 2, 3, 1])
        self.assertEqual([r['screen_selected'] for r in rows], [None, True, None, None, True])
        self.assertIsNone(rows[2]['dcf'])
        self.assertEqual(rows[3]['dcf_assumptions']['available_date'], '2026-03-01')
        self.assertFalse(result['paper_eligible'])

    def test_limit_validation_and_empty_history(self):
        doc, payload = inputs()
        for limit in (-1, True, 1.5, '1'):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'assumptions_history': [], 'max_assumptions_age_days': limit})
        with self.assertRaises(ValueError):
            evaluate(doc, {**payload, 'max_assumptions_age_days': 1})
        rows = evaluate(doc, {**payload, 'assumptions_history': [],
                              'max_assumptions_age_days': 0})['observations']
        self.assertTrue(all(r['dcf_assumptions']['status'] == 'MISSING' and r['dcf'] is None for r in rows))

    def test_without_limit_old_assumptions_remain_available(self):
        doc, payload = inputs()
        payload['assumptions_history'] = [dict(available_date='2000-01-01', growth=.03,
                                                discount=.1, terminal_growth=.02, years=10)]
        self.assertTrue(all(r['dcf_assumptions']['status'] == 'AVAILABLE'
                            for r in evaluate(doc, payload)['observations']))
