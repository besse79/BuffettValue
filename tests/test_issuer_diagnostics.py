import json
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from buffettvalue.api import app


class DiagnosticsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        environment = patch.dict(os.environ, {"BUFFETTVALUE_REPORT_DIR": tmp.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.directory = Path(tmp.name)/"research-coverage"
        self.directory.mkdir()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.path = "/v1/research/coverage"
        row = dict(cik=123, symbols=["TEST"], companyfacts_sha256="a"*64,
                   observed="2025-01-03T02:00:00Z", paper_eligible=False,
                   quote={"private_identifier": "unpublished"},
                   latest={"roe": 0.0, "net_margin": 0.1}, quality=0)
        scenarios = {name: {"intrinsic_per_share": 20} for name in
                     ("pessimistic", "central", "optimistic")}
        self.study = dict(row, scenarios=scenarios, blockers=["DEBT_UNRESOLVED"], debt_review={})
        self.strict = dict(row, scenarios={}, blockers=["SEC_NOT_OBSERVED"])

    def publish(self, duplicate=False):
        manifest = {"session": "2025-01-02"}
        for label, policy, row in (("study", "ACCEPTANCE_ONLY", self.study),
                                    ("strict", "LOCAL_RECEIPT_REQUIRED", self.strict)):
            data = json.dumps(dict(schema=1, session=manifest["session"], policy=policy,
                                   paper_eligible=False, signal_generated=False,
                                   issuers=[row, row] if duplicate else [row])).encode()
            manifest[label] = sha256(data).hexdigest()
            (self.directory / (manifest[label] + ".json")).write_bytes(data)
        (self.directory/"manifest.json").write_text(json.dumps(manifest))
        return manifest

    def test_only_diagnostics_leave_server(self):
        self.publish()
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 200)
        for private in ("unpublished", "private_identifier", "intrinsic_per_share", "a"*64):
            self.assertNotIn(private, response.text)
        report = response.json()
        self.assertEqual(report["reviewed_count"], 1)
        self.assertEqual(report["receipt_count"], 0)
        self.assertFalse(report["paper_eligible"])
        row = report["issuers"][0]
        self.assertEqual(row["receipt_blockers"], ["SEC_NOT_OBSERVED"])
        self.assertNotIn("roe", row["missing"])
        self.assertNotIn("fcf_resilience", row["missing"])
        self.assertIn("roic", row["missing"])

    def test_unavailable_or_tampered_snapshot_is_not_an_empty_universe(self):
        self.assertEqual(self.client.get(self.path).status_code, 503)
        stamp = self.publish()
        (self.directory/(stamp["strict"]+".json")).write_bytes(b"{}")
        self.assertEqual(self.client.get(self.path).status_code, 503)
        self.publish(duplicate=True)
        self.assertEqual(self.client.get(self.path).status_code, 503)
        self.strict["symbols"] = ["OTHER"]
        self.publish()
        self.assertEqual(self.client.get(self.path).status_code, 503)

    def test_late_receipt_cannot_be_qualified(self):
        self.strict = self.study
        self.publish()
        self.assertEqual(self.client.get(self.path).status_code, 503)

    def test_mixed_versions_and_transactions_rejected(self):
        for key, value in (("companyfacts_sha256", "0"*64), ("paper_eligible", True),
                           ("blockers", ["private data"]), ("observed", "2025-01-03")):
            before = self.strict[key]
            self.strict[key] = value
            self.publish()
            self.assertEqual(self.client.get(self.path).status_code, 503)
            self.strict[key] = before
