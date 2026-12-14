import json
import tempfile
import unittest
from pathlib import Path
from buffettvalue.sec_download import fetch_companyfacts

class Response:
    def __init__(self, data):
        self.data = data
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, size):
        return self.data

class DownloadTests(unittest.TestCase):
    def test_valid_download_cache_and_headers(self):
        seen = []
        def opener(request, timeout):
            seen.append((request.full_url, request.get_header("User-agent"), timeout))
            return Response(json.dumps({"cik": 123, "facts": {}}).encode())
        with tempfile.TemporaryDirectory() as temp:
            doc, path = fetch_companyfacts(123, "BuffettValue Research contact@example.org", temp, opener)
            self.assertEqual(doc["cik"], 123)
            self.assertEqual(json.loads(Path(path).read_text())["cik"], 123)
            self.assertIn("CIK0000000123", seen[0][0])
            self.assertIn("contact@example.org", seen[0][1])

    def test_reject_bad_user_agent(self):
        with self.assertRaises(ValueError):
            fetch_companyfacts(123, "anonymous", "/tmp/unused")

    def test_reject_empty_or_placeholder_contact_before_network(self):
        for value in (None, "", "BuffettValue Research REPLACE_WITH_REAL_EMAIL"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "SEC_USER_AGENT"):
                fetch_companyfacts(123, value, "/tmp/unused",
                                   lambda *_args, **_kwargs: self.fail("invalid config must fail before network"))

    def test_reject_wrong_cik_without_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                fetch_companyfacts(123, "Research contact@example.org", temp,
                                   lambda req, timeout: Response(b'{"cik":124,"facts":{}}'))
            self.assertEqual(list(Path(temp).glob("*.json")), [])

    def test_reject_missing_facts(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                fetch_companyfacts(123, "Research contact@example.org", temp,
                                   lambda req, timeout: Response(b'{"cik":123}'))

    def test_reject_fractional_cik(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                fetch_companyfacts(123, "Research contact@example.org", temp,
                                   lambda req, timeout: Response(b'{"cik":123.5,"facts":{}}'))
            self.assertEqual(list(Path(temp).glob("*.json")), [])

    def test_failed_replace_cleans_temporary_cache(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(Path, "replace", side_effect=OSError("fixture failure")):
                with self.assertRaises(OSError):
                    fetch_companyfacts(123, "Research contact@example.org", temp,
                                       lambda req, timeout: Response(b'{"cik":123,"facts":{}}'))
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_receipt_is_durable_across_revisions_and_concurrent_readers(self):
        from concurrent.futures import ThreadPoolExecutor
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as temp:
            def read(version):
                payload = json.dumps(dict(cik=123, facts={}, revision=version)).encode()
                result, path = fetch_companyfacts(123, "Research contact@example.org", temp,
                                                  lambda req, timeout: Response(payload))
                receipt = result["local_sec_receipt"]
                self.assertEqual(receipt["sha256"], sha256(payload).hexdigest())
                return receipt
            with ThreadPoolExecutor(max_workers=3) as pool:
                observed = list(pool.map(read, [1, 1, 1]))
            self.assertEqual(observed, [observed[0]]*3)
            self.assertNotEqual(read(2)["sha256"], observed[0]["sha256"])
            self.assertEqual(observed[0], read(1))
            self.assertEqual(len(list(Path(temp).glob("versions/CIK0000000123/*.gz"))), 2)
            self.assertNotIn("local_sec_receipt", json.loads((Path(temp)/"CIK0000000123.json").read_bytes()))
