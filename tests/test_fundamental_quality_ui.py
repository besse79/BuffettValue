"""Guard the explicit SEC quality profile presentation in the DCF page."""
from pathlib import Path
import unittest


PAGE = (Path(__file__).resolve().parents[1] / "web/app/page.jsx").read_text()


class FundamentalQualityUiTests(unittest.TestCase):
    def test_quality_profile_renders_cutoff_filing_and_ratios(self):
        self.assertIn("result.fundamental_quality", PAGE)
        for field in ("as_of", "latest.period_start", "latest.period_end", "latest.filed",
                      "latest.accession", "latest.operating_margin", "latest.net_margin",
                      "latest.fcf_margin", "latest.revenue_growth", "latest.roe",
                      "fcf_resilience"):
            self.assertIn("fundamental_quality"+"."+field, PAGE)
        self.assertIn("aucun signal ni ordre", PAGE)

    def test_unresolved_profile_has_explicit_reason(self):
        self.assertIn("Ratios non calculés", PAGE)
        self.assertIn("fundamental_quality.reason", PAGE)


if __name__ == "__main__":
    unittest.main()
