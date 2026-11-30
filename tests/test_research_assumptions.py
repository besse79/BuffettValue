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
