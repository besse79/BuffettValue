import unittest
from fastapi.testclient import TestClient
from buffettvalue.api import app
from buffettvalue.web import EXAMPLE

class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
    def test_health(self):
        self.assertFalse(self.client.get("/health").json()["paper_enabled"])
    def test_paper_status_is_read_only_and_explains_blockers(self):
        response = self.client.get("/v1/paper/status")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper_enabled"])
        self.assertFalse(result["paper_eligible"])
        self.assertEqual(result["initial_capital_eur"], "500.00")
        self.assertEqual(result["positions"], [])
        self.assertIsNone(result["cash_eur"])
        self.assertTrue(result["ineligibility_reasons"])

    def test_dcf(self):
        r=self.client.post("/v1/dcf",json=EXAMPLE)
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json()["paper_eligible"])
    def test_invalid(self):
        for changes in ({"years":1.5},{"discount":0},{"unexpected":1}):
            self.assertEqual(self.client.post("/v1/dcf",json={**EXAMPLE,**changes}).status_code,422)
