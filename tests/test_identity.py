import json
import unittest

from buffettvalue.identity import fetch_mkd_identity, resolve_identity, resolve_sec_ticker
from buffettvalue.sec_download import fetch_ticker_directory


class Response:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.data


class IdentityTests(unittest.TestCase):
    def test_sec_directory_parses_official_shape_and_contact_header(self):
        seen = []

        def opener(request, timeout):
            seen.append((request.full_url, request.get_header("User-agent"), timeout))
            return Response(json.dumps({"fields": ["cik", "name", "ticker", "exchange"],
                "data": [[320193, "Apple Inc.", "AAPL", "Nasdaq"]]}).encode())

        rows = fetch_ticker_directory("BuffettValue Research contact@example.org", opener)
        self.assertEqual(rows, [{"cik": 320193, "name": "Apple Inc.",
                                 "ticker": "AAPL", "exchange": "Nasdaq"}])
        self.assertIn("company_tickers_exchange.json", seen[0][0])
        self.assertIn("contact@example.org", seen[0][1])
        self.assertEqual(seen[0][2], 25)

    def test_sec_directory_rejects_bad_schema_and_rows(self):
        for payload in (
            {"fields": ["ticker", "cik"], "data": []},
            {"fields": ["cik", "name", "ticker", "exchange"],
             "data": [[320193, "Apple Inc.", "AAPL", 7]]},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                fetch_ticker_directory("Research contact@example.org",
                    lambda *_args, **_kwargs: Response(json.dumps(payload).encode()))

    def test_sec_directory_keeps_unlisted_rows_but_they_cannot_be_resolved(self):
        rows = fetch_ticker_directory("Research contact@example.org",
            lambda *_args, **_kwargs: Response(json.dumps({
                "fields": ["cik", "name", "ticker", "exchange"],
                "data": [[1834261, "Core Specialty Insurance Holdings, Inc.", "CORE", None]],
            }).encode()))
        self.assertIsNone(rows[0]["exchange"])
        with self.assertRaisesRegex(LookupError, "UNSUPPORTED"):
            resolve_sec_ticker(rows, "CORE")

    def test_ticker_resolves_only_one_supported_sec_exchange(self):
        directory = [{"cik": 320193, "name": "Apple Inc.",
                      "ticker": "AAPL", "exchange": "Nasdaq"}]
        result = resolve_sec_ticker(directory, " aapl ")
        self.assertEqual(result["mic"], "XNAS")
        self.assertEqual(result["cik"], 320193)
        with self.assertRaisesRegex(LookupError, "AMBIGUOUS"):
            resolve_sec_ticker(directory * 2, "AAPL")
        with self.assertRaisesRegex(LookupError, "NOT_FOUND"):
            resolve_sec_ticker(directory, "MSFT")
        with self.assertRaisesRegex(LookupError, "UNSUPPORTED"):
            resolve_sec_ticker([{**directory[0], "exchange": "OTC"}], "AAPL")

    def test_exact_mkd_listing_and_issuer_name_are_required(self):
        seen = []

        def opener(request, timeout):
            seen.append(request.full_url)
            return Response(json.dumps({"instrument_id": "e33f9e36-8645-fe53-7556-79e6ab700a5c",
                "name": "Apple Inc.", "symbol": "AAPL", "mic": "XNAS",
                "currency": "USD"}).encode())

        result = fetch_mkd_identity(base_url="http://127.0.0.1:8100", symbol="AAPL",
                                    mic="XNAS", as_of="2026-12-10T08:00:00Z",
                                    opener=opener)
        self.assertEqual(result["currency"], "USD")
        self.assertIn("as_of=2026-12-10T08%3A00%3A00Z", seen[0])
        for change in ({"symbol": "AAPL.A", "mic": "XNAS"},
                       {"symbol": "AAPL", "mic": "XNYS"},
                       {"currency": "GBP"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                fetch_mkd_identity(base_url="http://127.0.0.1:8100", symbol="AAPL",
                    mic="XNAS", as_of="2026-12-10T08:00:00Z",
                    opener=lambda *_args, **_kwargs: Response(json.dumps({
                        "instrument_id": "e33f9e36-8645-fe53-7556-79e6ab700a5c",
                        "name": "Apple Inc.", "symbol": "AAPL", "mic": "XNAS",
                        "currency": "USD", **change}).encode()))

    def test_identity_fails_closed_on_name_mismatch_and_keeps_financial_eligibility_false(self):
        directory = [{"cik": 320193, "name": "Apple Inc.",
                      "ticker": "AAPL", "exchange": "Nasdaq"}]
        result = resolve_identity(ticker="AAPL", sec_user_agent="Research a@b.com",
            mkd_base_url="http://127.0.0.1:8100", as_of="2026-12-10T08:00:00Z",
            ticker_fetcher=lambda _ua: directory,
            identity_fetcher=lambda **_kwargs: {"symbol": "AAPL", "mic": "XNAS",
                "mkd_name": "Apple Inc.", "instrument_id": "e33f9e36-8645-fe53-7556-79e6ab700a5c",
                "currency": "USD"})
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["live_execution_authorized"])
        with self.assertRaisesRegex(LookupError, "NAME_MISMATCH"):
            resolve_identity(ticker="AAPL", sec_user_agent="Research a@b.com",
                mkd_base_url="http://127.0.0.1:8100", as_of="2026-12-10T08:00:00Z",
                ticker_fetcher=lambda _ua: directory,
                identity_fetcher=lambda **_kwargs: {"symbol": "AAPL", "mic": "XNAS",
                    "mkd_name": "Different Company", "instrument_id": "e33f9e36-8645-fe53-7556-79e6ab700a5c",
                    "currency": "USD"})


if __name__ == "__main__":
    unittest.main()
