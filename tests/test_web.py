import http.client
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode
from buffettvalue.web import Handler, page


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        result = (response.status, response.read().decode(), dict(response.getheaders()))
        conn.close()
        return result

    def test_health(self):
        status, body, _ = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertIn('"dcf_enabled":false', body)

    def test_home_has_no_manual_valuation_form_or_financial_presets(self):
        status, body, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Company Facts SEC et un cours MKD avec provenance", body)
        self.assertNotIn("<form", body)
        for preset in ("1000000000", "2000000000", "500000000", "value=25"):
            self.assertNotIn(preset, body)

    def test_calculate_refuses_unprovenanced_input(self):
        payload=urlencode({"free_cash_flow":1000000000,"growth":0.05,"discount":0.1,
                           "terminal_growth":0.02,"years":10,"net_debt":2000000000,
                           "shares":500000000,"price":25})
        status, body, headers = self.request("POST", "/calculate", payload)
        self.assertEqual(status, 422)
        self.assertNotIn("intrinsic_per_share", body)
        self.assertIn("Calcul refusé", body)
        self.assertIn("no-store", headers["Cache-Control"])

    def test_unknown_path(self):
        self.assertEqual(self.request("POST", "/unknown")[0], 404)

    def test_escape(self):
        self.assertIn("&lt;script&gt;", page(error="<script>"))
