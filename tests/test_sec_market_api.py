import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from buffettvalue.api import app


def sec_document():
    cik = 320193
    accession = "0000320193-25-000010"
    filed = "2025-02-01"
    end = "2024-12-31"

    def fact(value, *, start=None):
        row = {"end": end, "filed": filed, "form": "10-K", "accn": accession, "val": value}
        if start is not None:
            row["start"] = start
        return row

    us_gaap = {
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [fact(1000, start="2024-01-01")]}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [fact(100, start="2024-01-01")]}},
        "LongTermDebtCurrent": {"units": {"USD": [fact(100)]}},
        "LongTermDebtNoncurrent": {"units": {"USD": [fact(500)]}},
        "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [fact(200)]}},
        "CommonStockSharesOutstanding": {"units": {"shares": [fact(50)]}},
    }
    return {
        "cik": cik,
        "entityName": "Example Corp",
        "facts": {
            "us-gaap": us_gaap,
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [fact(50)]}}},
        },
    }


class AutomatedSecMarketTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.today = datetime.now(timezone.utc).date()
        self.price_day = self.today - timedelta(days=3)
        self.quote = {
            "date": self.price_day.isoformat(),
            "observed_at": (self.price_day + timedelta(days=1)).isoformat() + "T12:00:00Z",
            "currency": "USD",
            "quality_status": "staged_unverified",
            "close": 50.0,
        }
        self.payload = {
            "cik": 320193,
            "instrument_id": "00000000-0000-0000-0000-000000000001",
            "currency": "USD",
            "growth": 0.05,
            "discount": 0.10,
            "terminal_growth": 0.02,
            "years": 10,
        }

        self.identity = dict(cik=320193, instrument_id=self.payload["instrument_id"], symbol="AAPL",
                             mic="XNAS", currency="USD", valid_from="2020-01-01")
        resolver = patch("buffettvalue.api.resolve_identity", return_value=self.identity)
        self.resolve = resolver.start()
        self.addCleanup(resolver.stop)

    def test_crossed_issuer_or_expired_identity_rejected_before_fetch(self):
        for code, change in [(409, {"cik": 1}), (409, {"currency": "EUR"}),
                             (422, {"valid_to": self.price_day.isoformat()}),
                             (409, {"mic": "XNYS"})]:
            self.resolve.return_value = dict(self.identity, **change)
            identity = dict(self.identity, **change) if "valid_to" in change else self.identity
            with patch.dict(os.environ, {"SEC_USER_AGENT": "BuffettValue Research qa@example.com"}), patch(
                    "buffettvalue.api.observed_history",
                    return_value={"instrument_identity": identity, "items": [self.quote]}), patch(
                    "buffettvalue.api.sec_download.fetch_companyfacts") as fetch:
                response = self.client.post("/v1/dcf/sec-market", json=self.payload)
                self.assertEqual(response.status_code, code)
                fetch.assert_not_called()

    def test_auto_sec_and_mkd_are_point_in_time_and_research_only(self):
        with patch.dict(os.environ, {"SEC_USER_AGENT": "BuffettValue Research qa@example.com"}):
            with patch("buffettvalue.api.observed_history", return_value={"items": [self.quote], "instrument_identity": self.identity}) as mkd:
                with patch("buffettvalue.api.sec_download.fetch_companyfacts",
                           return_value=(sec_document(), Path("/tmp/CIK0000320193.json"))) as sec:
                    response = self.client.post("/v1/dcf/sec-market", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["fundamentals_source"], "SEC_COMPANYFACTS")
        self.assertEqual(result["price_source"], "MKD_OBSERVED")
        self.assertEqual(result["price_quality"], "staged_unverified")
        self.assertEqual(result["price_date"], self.price_day.isoformat())
        self.assertEqual(result["fundamentals_as_of"], (self.price_day - timedelta(days=1)).isoformat())
        self.assertEqual(result["sec"]["fcf"]["free_cash_flow_usd"], 900)
        self.assertEqual(result["sec"]["net_debt"]["value_usd"], 400)
        self.assertFalse(result["paper_eligible"])
        self.assertEqual(set(result["research_sensitivity"]["results"]),
                         {"pessimistic", "central", "optimistic"})
        self.assertFalse(result["research_sensitivity"]["paper_eligible"])
        mkd.assert_called_once()
        sec.assert_called_once_with(320193, user_agent="BuffettValue Research qa@example.com",
                                    cache_dir=os.path.expanduser("~/.cache/buffettvalue/sec"))

    def test_eur_quote_is_converted_for_usd_fundamentals(self):
        from decimal import Decimal
        payload = dict(self.payload, currency="EUR")
        self.identity["currency"] = self.quote["currency"] = "EUR"
        with patch.dict(os.environ, {"SEC_USER_AGENT": "BuffettValue Research qa@example.com"}):
            with patch("buffettvalue.api.observed_history", return_value={"items": [self.quote], "instrument_identity": self.identity}):
                with patch("buffettvalue.api.sec_download.fetch_companyfacts",
                           return_value=(sec_document(), Path("/tmp/CIK0000320193.json"))):
                    with patch("buffettvalue.api.to_eur",
                               side_effect=lambda amount, *args: Decimal(str(amount)) * Decimal("0.8")) as fx:
                        response = self.client.post("/v1/dcf/sec-market", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["price_currency"], "EUR")
        self.assertEqual(result["price_eur"], 50.0)
        self.assertIsNotNone(result["intrinsic_eur"])
        fx_cutoff = datetime.fromisoformat(self.quote["observed_at"].replace("Z", "+00:00"))
        self.assertEqual(fx.call_args_list[0].args, (1, "USD", self.price_day, fx_cutoff))
        self.assertEqual(fx.call_args_list[1].args, (result["intrinsic_per_share"], "USD", self.price_day, fx_cutoff))
        self.assertFalse(result["paper_eligible"])

    def test_missing_sec_user_agent_fails_closed(self):
        with patch.dict(os.environ, {"SEC_USER_AGENT": ""}):
            with patch("buffettvalue.api.sec_download.fetch_companyfacts") as sec:
                response = self.client.post("/v1/dcf/sec-market", json=self.payload)
        self.assertEqual(response.status_code, 503)
        sec.assert_not_called()

    def test_stale_mkd_quote_fails_closed(self):
        stale_quote = dict(self.quote)
        stale_day = self.today - timedelta(days=5)
        stale_quote["date"] = stale_day.isoformat()
        stale_quote["observed_at"] = (stale_day + timedelta(days=1)).isoformat() + "T12:00:00Z"
        with patch.dict(os.environ, {"SEC_USER_AGENT": "BuffettValue Research qa@example.com"}):
            with patch("buffettvalue.api.observed_history", return_value={"items": [stale_quote]}):
                with patch("buffettvalue.api.sec_download.fetch_companyfacts") as sec:
                    response = self.client.post("/v1/dcf/sec-market", json=self.payload)
        self.assertEqual(response.status_code, 404)
        sec.assert_not_called()

    def test_unavailable_mkd_quote_fails_closed(self):
        with patch.dict(os.environ, {"SEC_USER_AGENT": "BuffettValue Research qa@example.com"}):
            with patch("buffettvalue.api.observed_history", return_value={"items": []}):
                with patch("buffettvalue.api.sec_download.fetch_companyfacts") as sec:
                    response = self.client.post("/v1/dcf/sec-market", json=self.payload)
        self.assertEqual(response.status_code, 404)
        sec.assert_not_called()


if __name__ == "__main__":
    unittest.main()
