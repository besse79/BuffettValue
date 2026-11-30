import unittest

from buffettvalue.research import screen_backtest
from test_research_cli import inputs


class ResearchDiagnosticsTests(unittest.TestCase):
    def test_decisions_and_counts_include_independent_reasons(self):
        doc, payload = inputs()
        payload.update(min_quality=6, min_margin=.99)
        result = screen_backtest(doc, **payload)
        first, second, _ = result["observations"]
        self.assertIsNone(first["screen_selected"])
        self.assertIn("QUALITY_INSUFFICIENT_HISTORY", first["screen_reasons"])
        self.assertIn("SHARES_MISSING", first["dcf_blockers"])
        self.assertFalse(second["screen_selected"])
        self.assertEqual(second["screen_reasons"],
                         ["QUALITY_BELOW_THRESHOLD", "MARGIN_BELOW_THRESHOLD"])
        counts = result["screen"]["reason_counts"]
        for reason in second["screen_reasons"]:
            self.assertEqual(counts[reason], sum(reason in row["screen_reasons"]
                                                  for row in result["observations"]))

    def test_dated_inputs_expire_and_recover_after_availability(self):
        doc, payload = inputs()
        payload["prices"] = [dict(date=day, price=10, currency="USD") for day in
                             ("2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04")]
        payload.update(net_debt_history=[dict(available_date="2026-02-28", net_debt_usd=0, currency="USD"),
                                         dict(available_date="2026-03-03", net_debt_usd=0, currency="USD")],
                       max_net_debt_age_days=2,
                       assumptions_history=[dict(available_date="2026-03-01", growth=.03, discount=.1,
                                                 terminal_growth=.02, years=10)],
                       max_assumptions_age_days=1)
        rows = screen_backtest(doc, **payload)["observations"]
        self.assertEqual(rows[0]["dcf_blockers"], ["ASSUMPTIONS_MISSING"])
        self.assertEqual(rows[1]["dcf_blockers"], [])
        self.assertEqual(rows[2]["dcf_blockers"], ["ASSUMPTIONS_STALE", "NET_DEBT_STALE"])
        self.assertEqual(rows[3]["dcf_blockers"], ["ASSUMPTIONS_STALE"])
        self.assertIsNone(rows[2]["screen_selected"])

    def test_nonpositive_equity_is_undecidable(self):
        doc, payload = inputs()
        payload["net_debt_usd"] = 1e9
        row = screen_backtest(doc, **payload)["observations"][1]
        self.assertEqual(row["dcf_blockers"], [])
        self.assertIsNone(row["screen_selected"])
        self.assertIn("NONPOSITIVE_INTRINSIC_VALUE", row["screen_reasons"])
