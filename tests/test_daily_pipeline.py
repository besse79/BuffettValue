import unittest
from datetime import datetime, timezone
from pathlib import Path
import json
import tempfile

from buffettvalue.daily_pipeline import run_daily_scan
from test_fundamentals import synthetic_companyfacts


INSTRUMENT_ID = "00000000-0000-0000-0000-000000000123"


def market_doc(omit_latest=False, omit_field=None, first_day=None, identity_valid_from="2020-01-01"):
    # Frozen NYSE-session fixture for Nov 24–Dec 7, 2026 (Thanksgiving excluded).
    days = ["2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30",
            "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]
    if omit_latest:
        days.pop()
    if first_day:
        days = [day for day in days if day >= first_day]
    items = []
    for day in days:
        item = {"date": day, "close": 42.5, "currency": "USD",
                "quality_status": "staged_unverified", "provider": "yahoo",
                "revision": 1, "published_at": f"{day}T21:30:00Z",
                "first_available_at": f"{day}T22:00:00Z",
                "observed_at": f"{day}T22:00:00Z", "ingested_at": f"{day}T22:01:00Z"}
        if omit_field:
            item.pop(omit_field, None)
        items.append(item)
    return {"instrument_id": INSTRUMENT_ID, "paper_eligible": False,
            "point_in_time_verified": False,
            "instrument_identity": {"instrument_id": INSTRUMENT_ID, "provider": "yahoo",
                "symbol": "SYNTH", "mic": "XNAS", "currency": "USD",
                "valid_from": identity_valid_from, "valid_to": None},
            "items": items}


class DailyPipelineTests(unittest.TestCase):
    def setUp(self):
        self.universe = [{"ticker": "SYNTH", "cik": 1234567,
                          "instrument_id": INSTRUMENT_ID, "currency": "USD",
                          "symbol": "SYNTH", "mic": "XNAS", "valid_from": "2020-01-01",
                          "identity_confirmed": True}]
        self.as_of = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)
        self.calls = []

    def sec(self, cik, user_agent, cache_dir):
        self.calls.append(("sec", cik))
        return synthetic_companyfacts(), Path("/fixture/test-only.json")

    def test_scans_and_ranks_provenanced_facts_but_cannot_enable_paper(self):
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: market_doc(),
        )
        self.assertEqual(result["ranked_count"], 1)
        row = result["ranking"][0]
        self.assertEqual(row["status"], "RESEARCH_RANKED")
        self.assertEqual(row["score_basis"], "SEC_FCF_RESILIENCE")
        self.assertEqual(row["fundamentals_cutoff"], "2026-12-06")
        self.assertEqual(row["market"]["source"], "MKD_OBSERVED")
        self.assertFalse(row["paper_eligible"])
        self.assertEqual(result["paper"]["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper"]["paper_enabled"])
        self.assertFalse(result["paper"]["account_creation"])
        self.assertEqual(result["paper"]["status"], "BLOCKED")
        self.assertFalse(result["paper"]["live_execution_authorized"])
        self.assertIn("DCF_ENTRY_SIGNAL_NOT_COMPUTED", result["paper"]["blockers"])
        self.assertIn("BUFFETTVALUE_PAPER_DSN_NOT_CONFIGURED", result["paper"]["blockers"])
        self.assertIn("non certifiées", result["persistent_warning"])
        self.assertEqual(self.calls, [("sec", 1234567)])

    def test_missing_contact_and_unconfirmed_identity_make_no_source_requests(self):
        result = run_daily_scan(
            [dict(self.universe[0], identity_confirmed=False)], as_of=self.as_of,
            sec_user_agent="", cache_dir="/tmp/unused",
            sec_fetcher=self.sec,
            market_reader=lambda *a, **k: self.fail("MKD must not be queried"),
        )
        self.assertEqual(result["excluded"][0]["reason"],
                         "SEC_MKD_IDENTITY_CONFIRMATION_REQUIRED")
        self.assertEqual(self.calls, [])
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="", cache_dir="/tmp/unused",
            sec_fetcher=self.sec,
            market_reader=lambda *a, **k: self.fail("MKD must not be queried without SEC contact"),
        )
        self.assertEqual(result["excluded"][0]["reason"], "SEC_CONTACT_NOT_CONFIGURED")
        self.assertEqual(self.calls, [])

    def test_calendar_expected_session_rejects_stale_observation(self):
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: market_doc(omit_latest=True),
        )
        self.assertEqual(result["excluded"][0]["reason"],
                         "MKD_EXPECTED_SESSIONS_MISSING:2026-12-07")
        self.assertEqual(self.calls, [])

    def test_incomplete_mkd_source_contract_is_excluded_before_sec_fetch(self):
        doc = market_doc(omit_field="revision")
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["excluded"][0]["reason"],
                         "MKD_PROVENANCE_INCOMPLETE:revision")
        self.assertEqual(self.calls, [])

    def test_operator_and_mkd_identity_validity_must_match(self):
        doc = market_doc(identity_valid_from="2026-11-25")
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["excluded"][0]["reason"], "MKD_IDENTITY_VALIDITY_MISMATCH")
        self.assertEqual(self.calls, [])

    def test_history_before_confirmed_listing_date_is_rejected(self):
        entry = dict(self.universe[0], valid_from="2026-11-30")
        doc = market_doc(identity_valid_from="2026-11-30")
        result = run_daily_scan(
            [entry], as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["excluded"][0]["reason"], "MKD_BAR_OUTSIDE_IDENTITY_VALIDITY")
        self.assertEqual(self.calls, [])

    def test_missing_identity_start_date_fails_closed(self):
        doc = market_doc()
        doc["instrument_identity"].pop("valid_from")
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["excluded"][0]["reason"], "MKD_IDENTITY_VALID_FROM_REQUIRED")
        self.assertEqual(self.calls, [])

    def test_listing_date_is_inclusive_for_calendar_coverage(self):
        entry = dict(self.universe[0], valid_from="2026-11-30")
        doc = market_doc(first_day="2026-11-30", identity_valid_from="2026-11-30")
        result = run_daily_scan(
            [entry], as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["ranked_count"], 1)

    def test_history_beginning_after_listing_is_incomplete(self):
        entry = dict(self.universe[0], valid_from="2026-11-30")
        doc = market_doc(first_day="2026-12-01", identity_valid_from="2026-11-30")
        result = run_daily_scan(
            [entry], as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: doc,
        )
        self.assertEqual(result["excluded"][0]["reason"],
                         "MKD_EXPECTED_SESSIONS_MISSING:2026-11-30")
        self.assertEqual(self.calls, [])

    def test_identity_interval_start_is_inclusive_end_is_exclusive(self):
        from buffettvalue.market_calendar import identity_contains
        from datetime import date
        self.assertFalse(identity_contains(date(2026, 11, 29), date(2026, 11, 30), date(2026, 12, 8)))
        self.assertTrue(identity_contains(date(2026, 11, 30), date(2026, 11, 30), date(2026, 12, 8)))
        self.assertFalse(identity_contains(date(2026, 12, 8), date(2026, 11, 30), date(2026, 12, 8)))
        with self.assertRaisesRegex(ValueError, "MKD_IDENTITY_VALIDITY_DATE_REQUIRED"):
            identity_contains(date(2026, 12, 1), None, None)

    def test_persisted_report_keeps_history_and_latest_copy(self):
        from buffettvalue.daily_pipeline import persist_report
        report = {"as_of": self.as_of.isoformat(), "status": "BLOCKED",
                  "persistent_warning": "research only"}
        with tempfile.TemporaryDirectory() as directory:
            history = persist_report(report, directory)
            self.assertTrue(history.is_file())
            self.assertEqual(json.loads((Path(directory) / "latest.json").read_text()), report)
            another = persist_report(report, directory)
            self.assertNotEqual(history, another)
            self.assertEqual(len(list(Path(directory).glob("daily-*.json"))), 2)


if __name__ == "__main__":
    unittest.main()
