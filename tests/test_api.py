import unittest
from fastapi.testclient import TestClient
from buffettvalue.api import app
from buffettvalue.web import EXAMPLE

class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
    def test_health(self):
        self.assertFalse(self.client.get("/health").json()["paper_enabled"])
    def test_dcf(self):
        r=self.client.post("/v1/dcf",json=EXAMPLE)
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json()["paper_eligible"])
    def test_invalid(self):
        for changes in ({"years":1.5},{"discount":0},{"unexpected":1}):
            self.assertEqual(self.client.post("/v1/dcf",json={**EXAMPLE,**changes}).status_code,422)
