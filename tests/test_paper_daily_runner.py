import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from buffettvalue.paper_daily_runner import (
    paper_runner_status, run_daily_paper_pipeline,
)

SCENARIOS = {
    "policy_id": "explicit-test-dcf-v1", "max_net_debt_age_days": 550,
    "stop_loss_fraction": 0.1,
    "scenarios": [{"name": "downside", "growth": 0.0, "discount": 0.2,
                   "terminal_growth": 0.0, "years": 5}],
}
RISK = {"policy_id": "explicit-test-risk-v1", "stop_loss_fraction": 0.1,
        "max_positions": 5, "max_trade_risk_fraction": 0.02,
        "max_position_equity_fraction": 0.2}
UNIVERSE = [{"ticker": "TEST", "cik": 1, "instrument_id": "00000000-0000-0000-0000-000000000001",
             "currency": "USD", "symbol": "TEST", "mic": "XNAS",
             "valid_from": "2020-01-01", "identity_confirmed": True}]


class PaperDailyRunnerTests(unittest.TestCase):
    def test_default_disabled_runner_never_connects_even_with_candidates(self):
        calls = []
        report = {"as_of": "2026-12-01T20:00:00+00:00",
                  "candidate_signals": [{"signal_key": "candidate"}],
                  "persistent_warning": "staged_unverified — PAPER simulation only.",
                  "paper": {"live_execution_authorized": False}}

        def connect(_dsn):
            calls.append(_dsn)
            raise AssertionError("disabled runner must not open the PAPER DSN")

        result = run_daily_paper_pipeline(
            universe=UNIVERSE, as_of=datetime(2026, 12, 1, 20, tzinfo=timezone.utc),
            sec_user_agent="BuffettValue Research contact@example.org",
            cache_dir="/tmp/unused", paper_simulation_only=False,
            ledger_dsn="postgresql://isolated/paper",
            scenario_policy=SCENARIOS, risk_policy=RISK,
            generic_ledger_dsns=(), connect_factory=connect,
            scan_fn=lambda *args, **kwargs: dict(report))
        self.assertEqual(calls, [])
        self.assertEqual(result["paper_runner"]["status"], "BLOCKED")
        self.assertIn("PAPER_SIMULATION_ONLY_NOT_EXPLICIT_TRUE",
                      result["paper_runner"]["blockers"])
        self.assertFalse(result["paper_runner"]["paper_enabled"])
        self.assertFalse(result["paper_runner"]["account_creation"])
        self.assertTrue(result["candidate_signals"])

    def test_runner_requires_distinct_dsn_and_explicit_valid_policies(self):
        with tempfile.TemporaryDirectory() as directory:
            universe_path = Path(directory) / "universe.json"
            universe_path.write_text(json.dumps(UNIVERSE), encoding="utf-8")
            ready = paper_runner_status(
                paper_simulation_only=True, ledger_dsn="postgresql://isolated/paper",
                scenario_policy=SCENARIOS, risk_policy=RISK,
                sec_user_agent="BuffettValue Research contact@example.org",
                universe_path=str(universe_path))
            self.assertEqual(ready["blockers"], [])
            self.assertEqual(ready["status"], "READY")
            shared = paper_runner_status(
                paper_simulation_only=True, ledger_dsn="postgresql://shared/research?sslmode=disable",
                scenario_policy=SCENARIOS, risk_policy=RISK,
                sec_user_agent="BuffettValue Research contact@example.org",
                universe_path=str(universe_path),
                generic_ledger_dsns=("postgresql://shared/research?sslmode=require",))
            self.assertIn("PAPER_LEDGER_DSN_MUST_BE_SEPARATE_FROM_RESEARCH_OR_SHARED_LEDGER",
                          shared["blockers"])
            missing = paper_runner_status(
                paper_simulation_only=True, ledger_dsn="postgresql://isolated/paper",
                scenario_policy=None, risk_policy=None, sec_user_agent="",
                universe_path=None)
            self.assertIn("DCF_SCENARIO_POLICY_NOT_CONFIGURED", missing["blockers"])
            self.assertIn("PAPER_RISK_POLICY_NOT_CONFIGURED", missing["blockers"])
            self.assertIn("SEC_CONTACT_NOT_CONFIGURED", missing["blockers"])

    def test_cli_status_is_read_only_and_requires_literal_true(self):
        from buffettvalue.paper_daily_runner import main
        from io import StringIO
        from contextlib import redirect_stdout
        with patch.dict("os.environ", {"PAPER_SIMULATION_ONLY": "TRUE",
                                       "BUFFETTVALUE_PAPER_LEDGER_DSN": ""}, clear=False), \
             patch("buffettvalue.paper_daily_runner.run_daily_scan") as scan, \
             patch("buffettvalue.paper_daily_runner.run_daily_paper_cycle") as cycle:
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--status"]), 0)
        result = json.loads(output.getvalue())
        self.assertFalse(result["paper_enabled"])
        self.assertIn("PAPER_SIMULATION_ONLY_NOT_EXPLICIT_TRUE", result["blockers"])
        self.assertIn("BUFFETTVALUE_PAPER_LEDGER_DSN_NOT_CONFIGURED", result["blockers"])
        scan.assert_not_called()
        cycle.assert_not_called()

    def test_systemd_templates_schedule_only_runner_and_keep_default_disabled(self):
        root = Path(__file__).resolve().parents[1] / "deploy" / "systemd"
        service = (root / "buffettvalue-paper-daily@.service").read_text(encoding="utf-8")
        timer = (root / "buffettvalue-paper-daily@.timer").read_text(encoding="utf-8")
        self.assertIn("Environment=PAPER_SIMULATION_ONLY=false", service)
        self.assertIn("EnvironmentFile=-%h/.config/buffettvalue/paper.env", service)
        self.assertIn("-m buffettvalue.paper_daily_runner", service)
        self.assertIn("Unit=buffettvalue-paper-daily@%i.service", timer)
        self.assertIn("OnCalendar=Mon..Fri", timer)


if __name__ == "__main__":
    unittest.main()
