import unittest
from datetime import datetime, timezone
from pathlib import Path
import json
import tempfile
from contextlib import redirect_stdout
from io import StringIO

from buffettvalue.daily_pipeline import main, run_daily_scan, _identity_bound_date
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


def companyfacts_with_current_balance_sheet(*, include_shares=True, include_debt=True,
                                           future_revision=False, ambiguous_shares=False,
                                           ambiguous_debt=False):
    document = synthetic_companyfacts()
    tags = document["facts"]["us-gaap"]
    accession = "0000001234-26-000006"
    values = {
        "NetCashProvidedByUsedInOperatingActivities": 220,
        "PaymentsToAcquirePropertyPlantAndEquipment": 30,
        "OperatingIncomeLoss": 140,
        "RevenueFromContractWithCustomerExcludingAssessedTax": 800,
        "NetIncomeLoss": 100,
    }
    for tag, value in values.items():
        tags[tag]["units"]["USD"].append({
            "start": "2025-01-01", "end": "2025-12-31", "filed": "2026-02-15",
            "form": "10-K", "accn": accession, "val": value,
        })
    if include_shares:
        share_rows = [{
                "end": "2025-12-31", "filed": "2026-02-15", "form": "10-K",
                "accn": accession, "val": 2,
            }]
        if ambiguous_shares:
            share_rows.append({"end": "2025-12-31", "filed": "2026-02-15",
                               "form": "10-K", "accn": "0000001234-26-000008", "val": 3})
        document["facts"].setdefault("dei", {})["EntityCommonStockSharesOutstanding"] = {
            "units": {"shares": share_rows}}
    if include_debt:
        for tag, value in (("LongTermDebtCurrent", 10),
                           ("LongTermDebtNoncurrent", 20),
                           ("CashAndCashEquivalentsAtCarryingValue", 5)):
            rows = [{
                "end": "2025-12-31", "filed": "2026-02-15", "form": "10-K",
                "accn": accession, "val": value,
            }]
            if ambiguous_debt:
                rows.append({"end": "2025-12-31", "filed": "2026-02-15",
                             "form": "10-K", "accn": "0000001234-26-000008",
                             "val": value + 1})
            tags[tag] = {"units": {"USD": rows}}
    if future_revision and include_shares:
        document["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"].append({
            "end": "2025-12-31", "filed": "2026-12-07", "form": "10-K/A",
            "accn": "0000001234-26-000007", "val": 999,
        })
        for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 999),
                           ("PaymentsToAcquirePropertyPlantAndEquipment", 1)):
            tags[tag]["units"]["USD"].append({
                "start": "2025-01-01", "end": "2025-12-31", "filed": "2026-12-07",
                "form": "10-K/A", "accn": "0000001234-26-000007", "val": value,
            })
        if include_debt:
            for tag, value in (("LongTermDebtCurrent", 100),
                               ("LongTermDebtNoncurrent", 200),
                               ("CashAndCashEquivalentsAtCarryingValue", 50)):
                tags[tag]["units"]["USD"].append({
                    "end": "2025-12-31", "filed": "2026-12-07", "form": "10-K/A",
                    "accn": "0000001234-26-000007", "val": value,
                })
    return document


class DailyPipelineTests(unittest.TestCase):
    def setUp(self):
        self.universe = [{"ticker": "SYNTH", "cik": 1234567,
                          "instrument_id": INSTRUMENT_ID, "currency": "USD",
                          "symbol": "SYNTH", "mic": "XNAS", "valid_from": "2020-01-01",
                          "identity_confirmed": True}]
        self.as_of = datetime(2026, 12, 8, 8, tzinfo=timezone.utc)
        self.calls = []

    def dcf_policy(self):
        return {"policy_id": "test-explicit-v1", "max_net_debt_age_days": 550,
                "scenarios": [
            {"name": "downside", "growth": 0.0, "discount": 0.20,
             "terminal_growth": 0.0, "years": 5},
            {"name": "base", "growth": 0.03, "discount": 0.15,
             "terminal_growth": 0.01, "years": 10},
        ]}

    def sec(self, cik, user_agent, cache_dir):
        self.calls.append(("sec", cik))
        return synthetic_companyfacts(), Path("/fixture/test-only.json")

    def test_timezone_aware_mkd_identity_timestamps_keep_date_validity_gate(self):
        timestamp = "2026-11-27T22:39:03.469167+01:00"
        universe = [dict(self.universe[0], valid_from=timestamp)]
        result = run_daily_scan(
            universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=self.sec,
            market_reader=lambda *a, **k: market_doc(
                identity_valid_from=timestamp, first_day="2026-11-27"),
        )
        self.assertEqual(_identity_bound_date(timestamp).isoformat(), "2026-11-27")
        self.assertEqual(result["instruments_analyzed"], 1)
        self.assertEqual(result["ranked_count"], 1)
        self.assertEqual(result["excluded_count"], 0)
        self.assertFalse(result["ranking"][0]["paper_eligible"])

    def test_identity_timestamp_requires_explicit_timezone(self):
        with self.assertRaisesRegex(ValueError, "must have a timezone"):
            _identity_bound_date("2026-11-27T22:39:03")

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
        self.assertEqual(row["dcf"]["status"], "EXCLUDED")
        self.assertEqual(row["dcf"]["reason"], "DCF_SCENARIO_POLICY_NOT_CONFIGURED")
        self.assertFalse(row["paper_eligible"])
        self.assertEqual(result["paper"]["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper"]["paper_enabled"])
        self.assertFalse(result["paper"]["account_creation"])
        self.assertEqual(result["paper"]["status"], "BLOCKED")
        self.assertFalse(result["paper"]["live_execution_authorized"])
        self.assertIn("PAPER_CYCLE_DISABLED_BY_DEFAULT", result["paper"]["blockers"])
        self.assertIn("BUFFETTVALUE_PAPER_LEDGER_DSN_NOT_CONFIGURED", result["paper"]["blockers"])
        self.assertIn("non certifiées", result["persistent_warning"])
        self.assertEqual(self.calls, [("sec", 1234567)])

    def test_daily_dcf_uses_filed_fcf_shares_and_net_debt_with_explicit_scenarios(self):
        def sec(cik, user_agent, cache_dir):
            self.calls.append(("sec", cik))
            return companyfacts_with_current_balance_sheet(), Path("/fixture/test-only.json")

        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", sec_fetcher=sec,
            market_reader=lambda *a, **k: market_doc(),
            dcf_scenario_policy=self.dcf_policy(),
        )
        self.assertEqual(result["ranked_count"], 1)
        row = result["ranking"][0]
        self.assertEqual(row["dcf"]["status"], "RESEARCH_GATES_PASSED")
        self.assertEqual(row["dcf"]["policy_id"], "test-explicit-v1")
        self.assertEqual(row["candidate_signal"]["side"], "BUY")
        self.assertTrue(row["candidate_signal"]["simulation_only"])
        self.assertFalse(row["candidate_signal"]["paper_eligible"])
        self.assertFalse(row["candidate_signal"]["live_execution_authorized"])
        self.assertEqual(len(result["candidate_signals"]), 1)
        self.assertIn("staged_unverified", row["candidate_signal"]["warning"])
        inputs = row["dcf"]["filed_inputs"]
        self.assertEqual(inputs["free_cash_flow"]["value"], 190)
        self.assertEqual(inputs["free_cash_flow"]["accession"], "0000001234-26-000006")
        self.assertEqual(inputs["shares"]["value"], 2)
        self.assertEqual(inputs["shares"]["accession"], "0000001234-26-000006")
        self.assertEqual(inputs["net_debt"]["value"], 25)
        self.assertEqual(inputs["net_debt"]["accession"], "0000001234-26-000006")
        self.assertEqual(inputs["free_cash_flow"]["components"], {
            "period_start": "2025-01-01",
            "operating_cash_flow_usd": 220, "capex_usd": 30,
        })
        self.assertEqual(inputs["net_debt"]["components"]["components_usd"], {
            "LongTermDebtCurrent": 10,
            "LongTermDebtNoncurrent": 20,
            "CashAndCashEquivalentsAtCarryingValue": 5,
        })
        self.assertEqual(row["dcf"]["market_price_evidence"]["source"], "MKD_OBSERVED")
        self.assertFalse(row["dcf"]["signal_generated"])
        self.assertFalse(row["paper_eligible"])
        self.assertFalse(row["dcf"]["paper_eligible"])
        self.assertEqual(row["dcf"]["sec_cutoff"], "2026-12-06")

    def test_daily_dcf_requires_explicit_debt_freshness_policy_and_usd_price(self):
        document = companyfacts_with_current_balance_sheet()
        policy = self.dcf_policy()
        policy.pop("max_net_debt_age_days")
        result = run_daily_scan(
            self.universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused",
            sec_fetcher=lambda *a, **k: (document, Path("/fixture/test-only.json")),
            market_reader=lambda *a, **k: market_doc(), dcf_scenario_policy=policy,
        )
        self.assertEqual(result["ranking"][0]["dcf"]["reason"],
                         "DCF_MAX_NET_DEBT_AGE_DAYS_REQUIRED")

        eur_universe = [dict(self.universe[0], currency="EUR")]
        eur_market = market_doc()
        eur_market["instrument_identity"]["currency"] = "EUR"
        for item in eur_market["items"]:
            item["currency"] = "EUR"
        result = run_daily_scan(
            eur_universe, as_of=self.as_of, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused",
            sec_fetcher=lambda *a, **k: (document, Path("/fixture/test-only.json")),
            market_reader=lambda *a, **k: eur_market, dcf_scenario_policy=self.dcf_policy(),
        )
        self.assertEqual(result["ranking"][0]["dcf"]["reason"],
                         "DCF_SEC_USD_MARKET_CURRENCY_MISMATCH")

    def test_cli_rejects_non_object_scenario_policy_without_source_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            universe_path = Path(directory) / "universe.json"
            policy_path = Path(directory) / "policy.json"
            universe_path.write_text(json.dumps(self.universe), encoding="utf-8")
            policy_path.write_text(json.dumps([{"name": "invalid"}]), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                status = main(["--universe", str(universe_path),
                               "--dcf-scenario-policy", str(policy_path)])
        self.assertEqual(status, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["reason"], "DCF_SCENARIO_POLICY_MUST_BE_AN_OBJECT")
        self.assertEqual(self.calls, [])

    def test_daily_dcf_excludes_missing_balance_sheet_and_future_filed_revision(self):
        documents = {
            "missing_shares": companyfacts_with_current_balance_sheet(include_shares=False),
            "missing_debt": companyfacts_with_current_balance_sheet(include_debt=False),
            "ambiguous_shares": companyfacts_with_current_balance_sheet(ambiguous_shares=True),
            "ambiguous_debt": companyfacts_with_current_balance_sheet(ambiguous_debt=True),
            "future_revision": companyfacts_with_current_balance_sheet(future_revision=True),
        }
        for name, document in documents.items():
            with self.subTest(name=name):
                result = run_daily_scan(
                    self.universe, as_of=self.as_of,
                    sec_user_agent="QA Research qa@example.com", cache_dir="/tmp/unused",
                    sec_fetcher=lambda *a, doc=document, **k: (doc, Path("/fixture/test-only.json")),
                    market_reader=lambda *a, **k: market_doc(),
                    dcf_scenario_policy=self.dcf_policy(),
                )
                row = result["ranking"][0]
                if name == "missing_shares":
                    self.assertEqual(row["dcf"]["reason"], "DCF_SHARES_MISSING")
                elif name == "missing_debt":
                    self.assertEqual(row["dcf"]["reason"], "DCF_NET_DEBT_MISSING")
                elif name == "ambiguous_shares":
                    self.assertEqual(row["dcf"]["reason"], "DCF_SHARES_UNRESOLVED")
                elif name == "ambiguous_debt":
                    self.assertEqual(row["dcf"]["reason"], "DCF_NET_DEBT_UNRESOLVED")
                else:
                    self.assertEqual(row["dcf"]["status"], "RESEARCH_GATES_PASSED")
                    self.assertEqual(row["dcf"]["filed_inputs"]["free_cash_flow"]["value"], 190)
                    self.assertEqual(row["dcf"]["filed_inputs"]["shares"]["value"], 2)
                    self.assertEqual(row["dcf"]["filed_inputs"]["shares"]["filed_at"], "2026-02-15")
                    self.assertEqual(row["dcf"]["filed_inputs"]["net_debt"]["value"], 25)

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
