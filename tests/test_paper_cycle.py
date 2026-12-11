import os
import unittest
from datetime import datetime
from uuid import uuid4

from buffettvalue.paper_cycle import PAPER_WARNING, run_daily_paper_cycle


class DisabledPaperCycleTests(unittest.TestCase):
    def test_disabled_cycle_is_read_only_without_connecting_or_initializing(self):
        class Ledger:
            def __getattr__(self, name):
                raise AssertionError(f"disabled cycle accessed ledger.{name}")

        result = run_daily_paper_cycle({}, ledger=Ledger(),
                                      cycle_at=datetime.fromisoformat("2026-12-03T23:00:00+00:00"),
                                      market_reader=None, fx_reader=None)
        self.assertEqual(result["status"], "DISABLED")
        self.assertFalse(result["paper_enabled"])
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["live_execution_authorized"])
        self.assertIn("staged_unverified", result["persistent_warning"])


@unittest.skipUnless(os.getenv("BUFFETT_PAPER_TEST_DSN"), "isolated PostgreSQL DSN not configured")
class PostgresPaperCycleTests(unittest.TestCase):
    def test_first_post_signal_fill_is_idempotent_and_isolated(self):
        import psycopg
        from buffettvalue.paper_portfolio import PostgresPaperLedger

        account = "buffettvalue-paper-cycle-" + str(uuid4())
        instrument = str(uuid4())
        connection = psycopg.connect(os.environ["BUFFETT_PAPER_TEST_DSN"])
        self.addCleanup(connection.close)
        ledger = PostgresPaperLedger(connection)
        filed_inputs = {
            "free_cash_flow": {"value": 100, "filed_at": "2026-11-20", "period_end": "2026-09-30", "accession": "0000000001-26-000001"},
            "shares": {"value": 10, "filed_at": "2026-11-20", "period_end": "2026-09-30", "accession": "0000000001-26-000001"},
            "net_debt": {"value": 0, "filed_at": "2026-11-20", "period_end": "2026-09-30", "accession": "0000000001-26-000001"},
        }
        scenarios = [{"name": "explicit-test", "growth": 0.0, "discount": 0.1,
                      "terminal_growth": 0.02, "years": 10}]
        from buffettvalue.valuation import evaluate_dcf_scenarios
        model = evaluate_dcf_scenarios(
            filed_inputs=filed_inputs, price=10, quality_score=5, quality_max_score=6,
            sec_cutoff="2026-11-30", signal_at="2026-12-01T20:00:00+00:00",
            scenarios=scenarios)
        intrinsic = min(row["intrinsic_per_share"] for row in model["scenarios"])
        candidate = {
            "signal_key": __import__("hashlib").sha256(
                f"{instrument}|2026-12-01|test-policy|DCF_BUY".encode()).hexdigest(),
            "side": "BUY", "status": "CANDIDATE", "instrument_id": instrument,
            "symbol": "TEST", "mic": "XNAS", "currency": "EUR",
            "identity_valid_from": "2020-01-01", "identity_valid_to": None,
            "signal_at": "2026-12-01T20:00:00+00:00", "signal_market_date": "2026-12-01",
            "sec_cutoff": "2026-11-30", "reference_price": 10,
            "provider": "yahoo", "source": "MKD_OBSERVED", "quality_score": 5,
            "quality_max_score": 6, "dcf_intrinsic_value": intrinsic,
            "margin_of_safety": (intrinsic - 10) / intrinsic,
            "fundamentals_filed_at": "2026-11-20", "filed_inputs": filed_inputs,
            "scenarios": scenarios, "policy_id": "test-policy", "stop_loss_fraction": 0.1,
            "market_evidence": {
                "source": "MKD_OBSERVED", "instrument_id": instrument,
                "symbol": "TEST", "mic": "XNAS", "currency": "EUR",
                "provider": "yahoo", "date": "2026-12-01", "close": 10,
                "revision": 1, "quality_status": "staged_unverified",
                "published_at": "2026-12-01T19:00:00Z",
                "first_available_at": "2026-12-01T19:01:00Z",
                "ingested_at": "2026-12-01T19:02:00Z",
                "observed_at": "2026-12-01T19:01:00Z",
            }, "warning": PAPER_WARNING,
            "simulation_only": True, "paper_eligible": False,
            "live_execution_authorized": False,
        }
        report = {"as_of": "2026-12-01T20:00:00+00:00", "candidate_signals": [candidate],
                  "persistent_warning": PAPER_WARNING,
                  "paper": {"live_execution_authorized": False}}
        calls = []

        def market_reader(instrument_id, *, currency, mic, start, end, as_of):
            calls.append((start, end))
            day = start.isoformat()
            close = 10 if day == "2026-12-02" else (8 if day == "2026-12-03" else 8.5)
            row = {"date": day, "open": close, "high": close, "low": close,
                   "close": close, "volume": 1000, "currency": "EUR", "provider": "yahoo",
                   "revision": 1, "quality_status": "staged_unverified",
                   "published_at": f"{day}T21:01:00Z",
                   "first_available_at": f"{day}T21:02:00Z",
                   "ingested_at": f"{day}T21:02:00Z",
                   "observed_at": f"{day}T21:02:00Z"}
            identity = {"instrument_id": instrument, "symbol": "TEST", "mic": "XNAS",
                        "currency": "EUR", "provider": "yahoo", "valid_from": "2020-01-01",
                        "valid_to": None}
            return {"instrument_id": instrument, "paper_eligible": False,
                    "point_in_time_verified": False, "instrument_identity": identity,
                    "items": [row]}

        first = run_daily_paper_cycle(report, ledger=ledger,
            cycle_at=datetime.fromisoformat("2026-12-03T23:00:00+00:00"),
            market_reader=market_reader, fx_reader=None, account_id=account,
            paper_simulation_only=True)
        second = run_daily_paper_cycle(report, ledger=ledger,
            cycle_at=datetime.fromisoformat("2026-12-03T23:00:00+00:00"),
            market_reader=market_reader, fx_reader=None, account_id=account,
            paper_simulation_only=True)
        self.assertEqual(first["status"], "COMPLETED")
        self.assertEqual(len(first["fills"]), 1)
        self.assertEqual(second["status"], "DUPLICATE")
        self.assertEqual(calls, [(datetime(2026, 12, 2).date(), datetime(2026, 12, 2).date())])
        exit_signal = run_daily_paper_cycle(
            {**report, "candidate_signals": []}, ledger=ledger,
            cycle_at=datetime.fromisoformat("2026-12-04T08:00:00+00:00"),
            market_reader=market_reader, fx_reader=None, account_id=account,
            paper_simulation_only=True)
        self.assertEqual(exit_signal["pending"][0]["reason"], "EXIT_SIGNAL_AWAITS_NEXT_SESSION")
        exit_fill = run_daily_paper_cycle(
            {**report, "candidate_signals": []}, ledger=ledger,
            cycle_at=datetime.fromisoformat("2026-12-05T08:00:00+00:00"),
            market_reader=market_reader, fx_reader=None, account_id=account,
            paper_simulation_only=True)
        self.assertEqual(exit_fill["fills"][0]["side"], "SELL")
        self.assertEqual(exit_fill["fills"][0]["exit_reason"], "STOP")
        status = ledger.read_status(account)
        self.assertEqual(status["positions"], [])
        self.assertIn("staged_unverified", status["persistent_warning"])
        self.assertFalse(status["paper_eligible"])
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM bv_paper_trade WHERE account_id=%s", (account,))
            self.assertEqual(cur.fetchone()[0], 2)
            cur.execute("SELECT cash FROM bv_paper_account WHERE account_id=%s", (account,))
            self.assertGreater(float(cur.fetchone()[0]), 0)
        connection.rollback()
