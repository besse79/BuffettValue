import unittest
from fastapi.testclient import TestClient
from buffettvalue.api import app
import json
from pathlib import Path
import tempfile

EXAMPLE=json.loads((Path(__file__).resolve().parents[1]/"examples/dcf-example.json").read_text())

class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
    def test_health(self):
        self.assertFalse(self.client.get("/health").json()["paper_enabled"])
    def test_paper_status_is_read_only_and_explains_blockers(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"BUFFETT_PAPER_DSN": ""}):
            response = self.client.get("/v1/paper/status")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper_enabled"])
        self.assertFalse(result["paper_eligible"])
        self.assertEqual(result["initial_capital_eur"], "500.00")
        self.assertEqual(result["ledger_status"], "UNCONFIGURED")
        self.assertEqual(result["positions"], [])
        self.assertTrue(any("BUFFETT_PAPER_DSN" in reason for reason in result["ineligibility_reasons"]))
        self.assertIsNone(result["cash_eur"])
        self.assertTrue(result["ineligibility_reasons"])

    def test_daily_status_route_uses_persisted_diagnostics_and_fails_closed(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"SEC_USER_AGENT": "", "BUFFETTVALUE_UNIVERSE": "",
                                       "BUFFETTVALUE_PAPER_DSN": "",
                                       "BUFFETTVALUE_REPORT_DIR": "/tmp/no-buffett-report"}, clear=False):
            response = self.client.get("/v1/research/daily/status")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper_enabled"])
        self.assertFalse(result["account_creation"])
        self.assertIn("SEC_CONTACT_NOT_CONFIGURED", result["blockers"])
        self.assertIn("BUFFETTVALUE_UNIVERSE_NOT_CONFIGURED", result["blockers"])
        self.assertIn("BUFFETTVALUE_PAPER_LEDGER_UNAVAILABLE", result["blockers"])
        self.assertIn("DAILY_SCAN_REPORT_NOT_AVAILABLE", result["blockers"])

    def test_daily_status_rejects_universe_without_confirmed_validity_date(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            universe = Path(directory) / "universe.json"
            universe.write_text(json.dumps([{"ticker": "EXAMPLE"}]), encoding="utf-8")
            with patch.dict("os.environ", {"SEC_USER_AGENT": "", "BUFFETTVALUE_UNIVERSE": str(universe),
                                           "BUFFETTVALUE_PAPER_DSN": "",
                                           "BUFFETTVALUE_REPORT_DIR": str(Path(directory) / "reports")}, clear=False):
                result = self.client.get("/v1/research/daily/status").json()
        self.assertFalse(result["dated_universe_configured"])
        self.assertIn("BUFFETTVALUE_UNIVERSE_INVALID_OR_UNDATED", result["blockers"])

    def test_served_ui_has_no_financial_example_defaults(self):
        page=(Path(__file__).resolve().parents[1]/"web/app/page.jsx").read_text()
        for preset in ("free_cash_flow:1000000000","growth:.05","net_debt:2000000000",
                       "shares:500000000","price:25"):
            self.assertNotIn(preset,page)

    def test_manual_or_example_inputs_never_produce_a_dcf(self):
        self.assertEqual(self.client.post("/v1/dcf",json=EXAMPLE).status_code,422)

    def test_mkd_price_without_sec_fundamentals_never_produces_a_dcf(self):
        payload={"instrument_id":"00000000-0000-0000-0000-000000000001",
                 "currency":"USD","assumptions":EXAMPLE}
        self.assertEqual(self.client.post("/v1/dcf/market",json=payload).status_code,422)

    def test_local_sec_file_and_manual_price_never_produce_a_dcf(self):
        payload={**EXAMPLE,"sec_document":{"cik":320193}}
        self.assertEqual(self.client.post("/v1/dcf/sec",json=payload).status_code,422)

    def test_automated_dcf_fails_closed_without_sec_contact(self):
        from unittest.mock import patch
        payload={"cik":320193,"instrument_id":"00000000-0000-0000-0000-000000000001",
                 "currency":"USD","growth":0.05,"discount":0.1,
                 "terminal_growth":0.02,"years":10}
        with patch.dict("os.environ",{"SEC_USER_AGENT":""}):
            response=self.client.post("/v1/dcf/sec-market",json=payload)
        self.assertEqual(response.status_code,503)
        self.assertIn("SEC_USER_AGENT",response.json()["detail"])

    def test_invalid_sec_contact_returns_503_before_mkd_access(self):
        from unittest.mock import patch
        payload={"cik":320193,"instrument_id":"00000000-0000-0000-0000-000000000001",
                 "currency":"USD","growth":0.05,"discount":0.1,
                 "terminal_growth":0.02,"years":10}
        with patch.dict("os.environ",{"SEC_USER_AGENT":"invalid"}):
            with patch("buffettvalue.api.observed_history") as market:
                response=self.client.post("/v1/dcf/sec-market",json=payload)
        self.assertEqual(response.status_code,503)
        self.assertIn("~/.config/buffettvalue/sec.env",response.json()["detail"])
        market.assert_not_called()

    def test_sec_market_rejects_invalid_projection_before_fetch(self):
        payload={"cik":320193,"instrument_id":"00000000-0000-0000-0000-000000000001",
                 "currency":"USD","growth":0.05,"discount":0.1,
                 "terminal_growth":0.02,"years":1.5}
        self.assertEqual(self.client.post("/v1/dcf/sec-market",json=payload).status_code,422)
