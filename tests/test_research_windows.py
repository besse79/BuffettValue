from datetime import date
from unittest import TestCase

from buffettvalue.portfolio_research import simulate
from buffettvalue.research_windows import research_windows


class ResearchWindowsTests(TestCase):
    def setUp(self):
        days = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05"]
        self.end = date.fromisoformat(days[-1])
        quotes = {day: {"A": px} for day, px in zip(days, [20, 20, 17, 16])}
        values = {days[0]: {"A": dict(quality=6, available="2026-02-25",
                                      intrinsic=100, same_filing=True)}}
        metrics = {name: simulate(days, quotes, {d: 1 for d in days}, values, {}, fractional=mode)
                   for name, mode in (("fractional", True), ("whole", False))}
        metrics["spy_eur"] = -.01
        self.row = metrics["fractional"]
        self.data = dict(approved=False, counts=dict(latest=1),
                         metrics={p: "INSUFFICIENT_HISTORY" for p in ("1", "3", "6", "12", "24")})
        self.data["metrics"]["full"] = metrics

    def test_only_aggregate_results_exposed(self):
        result = research_windows(self.data, self.end, 1)
        self.assertFalse(result["approved"])
        self.assertIsNone(result["windows"]["24"])
        self.assertNotIn("history", result["windows"]["full"]["fractional"])
        self.assertEqual(result["windows"]["full"]["whole"]["transactions"], 2)

    def test_disagreeing_fills_charges_and_dates_are_rejected(self):
        for key, wrong in (("gross_return", 0), ("net_return", 0), ("turnover", 0),
                           ("slippage_eur", 0), ("paper_eligible", True), ("end", "2026-03-10"),
                           ("profit_factor", float("nan")), ("transactions", 3)):
            original, self.row[key] = self.row[key], wrong
            with self.assertRaises(ValueError):
                research_windows(self.data, self.end, 1)
            self.row[key] = original
        self.row["history"][1]["quantity"] = "0.001"
        with self.assertRaises(ValueError):
            research_windows(self.data, self.end, 1)

    def test_wrong_coverage_and_production_flags_are_rejected(self):
        with self.assertRaises(ValueError):
            research_windows(self.data, self.end, 2)
        self.data["approved"] = True
        with self.assertRaises(ValueError):
            research_windows(self.data, self.end, 1)
