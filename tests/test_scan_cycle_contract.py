from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from uuid import uuid4

from buffettvalue.daily_pipeline import run_daily_scan
from buffettvalue.paper_cycle import _recheck_scenarios, run_daily_paper_cycle, ScenarioEvidenceError
from buffettvalue.paper_daily_runner import run_daily_paper_pipeline
from buffettvalue.paper_portfolio import PostgresPaperLedger
from test_daily_pipeline import INSTRUMENT_ID, companyfacts_with_current_balance_sheet, market_doc
from test_paper_cycle import RISK_POLICY


class ScanCycleContractTests(TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2026-12-08T08:00:00+00:00")
        self.universe = [dict(ticker="SYNTH", cik=1234567, instrument_id=INSTRUMENT_ID,
                              currency="USD", symbol="SYNTH", mic="XNAS",
                              valid_from="2020-01-01", identity_confirmed=True)]
        self.policy = dict(policy_id="synthetic", max_net_debt_age_days=550,
                           stop_loss_fraction=.1, scenarios=[
                               dict(name="downside", growth=0., discount=.20, terminal_growth=0., years=5),
                               dict(name="base", growth=.03, discount=.15, terminal_growth=.01, years=10)])
        self.report = run_daily_scan(
            self.universe, as_of=self.now, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", market_reader=lambda *a, **k: market_doc(),
            sec_fetcher=lambda *a, **k: (companyfacts_with_current_balance_sheet(), Path("unused")),
            dcf_scenario_policy=self.policy)
        self.candidate, = self.report["candidate_signals"]

    def test_scanner_output_round_trip_preserves_every_scenario(self):
        before = deepcopy(self.candidate)
        evaluated = _recheck_scenarios(self.candidate)
        self.assertEqual(evaluated["scenarios"], before["scenarios"])
        self.assertEqual(self.candidate, before)
        self.assertEqual(_recheck_scenarios(dict(before, scenarios=self.policy["scenarios"])), evaluated)

    def test_tampering_with_other_scenario_is_not_hidden_by_minimum(self):
        for key in ("margin_of_safety", "intrinsic_per_share", "terminal_share_of_enterprise_value"):
            candidate = deepcopy(self.candidate)
            candidate["scenarios"][1][key] += 1
            with self.assertRaisesRegex(ScenarioEvidenceError, "OUTPUT_MISMATCH"):
                _recheck_scenarios(candidate)
        self.candidate["scenarios"][1]["assumptions"]["discount"] += .001
        with self.assertRaisesRegex(ScenarioEvidenceError, "OUTPUT_MISMATCH"):
            _recheck_scenarios(self.candidate)

    def test_reject_ambiguous_malformed_or_mixed_envelopes(self):
        rows = self.candidate["scenarios"]
        for malformed in ([], [None], [dict(rows[0], growth=.3)],
                          [dict(rows[0], assumptions=None)], [rows[0], self.policy["scenarios"][1]],
                          [dict(rows[0], assumptions=dict(rows[0]["assumptions"], name="other"))]):
            with self.assertRaisesRegex(ScenarioEvidenceError, "FORMAT_INVALID"):
                _recheck_scenarios(dict(self.candidate, scenarios=malformed))
        rows[0]["assumptions"]["years"] = True
        with self.assertRaisesRegex(ScenarioEvidenceError, "RECALCULATION_FAILED"):
            _recheck_scenarios(self.candidate)

    @skipUnless(os.getenv("BUFFETT_PAPER_TEST_DSN"), "isolated PostgreSQL required")
    def test_scanner_to_ledger_pending_duplicate_and_atomic_rejection(self):
        from contextlib import nullcontext
        import psycopg
        account = "buffettvalue-paper-contract-" + str(uuid4())
        connection = psycopg.connect(os.environ["BUFFETT_PAPER_TEST_DSN"])
        self.addCleanup(connection.close)
        ledger = PostgresPaperLedger(connection)
        ledger.initialize()

        def no_external_read(*args, **kwargs):
            self.fail("no post-signal session available yet")

        invalid = deepcopy(self.report)
        invalid["candidate_signals"][0]["scenarios"][1]["margin_of_safety"] = -1
        failed = run_daily_paper_pipeline(
            universe=self.universe, as_of=self.now, sec_user_agent="QA Research qa@example.com",
            cache_dir="/tmp/unused", paper_simulation_only=True, scenario_policy=self.policy,
            risk_policy=RISK_POLICY, ledger_dsn="postgresql://isolated/buffettvalue-paper-test",
            connect_factory=lambda _: nullcontext(connection), scan_fn=lambda *a, **k: invalid,
            account_id=account, market_reader=no_external_read, fx_reader=no_external_read)
        self.assertIn("PAPER_DCF_SCENARIO_OUTPUT_MISMATCH", failed["paper_runner"]["blockers"])
        for table in ("bv_paper_cycle", "bv_paper_signal", "bv_paper_account"):
            self.assertEqual(connection.execute(f"SELECT count(*) FROM {table} WHERE account_id=%s",
                                                (account,)).fetchone()[0], 0)
        def run():
            return run_daily_paper_cycle(self.report, ledger=ledger, cycle_at=self.now, account_id=account,
                                         market_reader=no_external_read, fx_reader=no_external_read,
                                         risk_policy=RISK_POLICY, paper_simulation_only=True)
        result = run()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["pending"][0]["reason"], "NO_POST_SIGNAL_SESSION_AVAILABLE")
        self.assertEqual(result["fills"], [])
        self.assertEqual(run()["status"], "DUPLICATE")
        status = ledger.read_status(account)
        self.assertEqual(len(status["recent_signals"]), 1)
        self.assertEqual(status["trade_count"], 0)
        connection.rollback()
