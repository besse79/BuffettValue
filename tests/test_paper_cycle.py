import os
import unittest
from datetime import datetime, timedelta
from uuid import uuid4

from buffettvalue.paper_cycle import PAPER_WARNING, run_daily_paper_cycle
from buffettvalue.paper_daily_runner import run_daily_paper_pipeline

RISK_POLICY = {"policy_id": "test-risk-v1", "stop_loss_fraction": 0.1,
               "max_positions": 5, "max_trade_risk_fraction": 0.02,
               "max_position_equity_fraction": 0.20}
UNIVERSE = [{"ticker": "TEST", "cik": 1,
             "instrument_id": "00000000-0000-0000-0000-000000000001",
             "currency": "USD", "symbol": "TEST", "mic": "XNAS",
             "valid_from": "2020-01-01", "identity_confirmed": True}]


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
        self._exercise(False)

    def test_expired_first_session_is_not_backdated(self):
        self._exercise(True)

    def test_delayed_observation_usd_and_dated_fx(self):
        self._exercise(False, "USD")

    def test_expired_buy_without_first_bar_is_not_kept_pending(self):
        self._exercise(True, publish=False)

    def _exercise(self, delayed, currency="EUR", *, publish=True):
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
            "symbol": "TEST", "mic": "XNAS", "currency": currency,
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
                "symbol": "TEST", "mic": "XNAS", "currency": currency,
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
        bar_available = {"enabled": False}

        def market_reader(instrument_id, *, currency, mic, start, end, as_of):
            calls.append((start, end))
            items = []
            for day_date in (start + timedelta(days=i)
                             for i in range((end - start).days + 1)):
                day = day_date.isoformat()
                if day == "2026-12-02" and not bar_available["enabled"]:
                    continue
                if day_date.weekday() >= 5:
                    continue
                close = 10 if day == "2026-12-02" else (8 if day == "2026-12-03" else 8.5)
                pub = (day_date + timedelta(days=1)).isoformat()
                items.append({"date": day, "open": close, "high": close, "low": close,
                              "close": close, "volume": 1000, "currency": currency, "provider": "yahoo",
                              "revision": 1, "quality_status": "staged_unverified",
                              "published_at": f"{pub}T13:00:00Z",
                              "first_available_at": f"{pub}T13:00:01Z",
                              "ingested_at": f"{pub}T13:00:01.050Z",
                              "observed_at": f"{pub}T13:00:01Z"})
            identity = {"instrument_id": instrument, "symbol": "TEST", "mic": "XNAS",
                        "currency": currency, "provider": "yahoo", "valid_from": "2020-01-01T22:39:03.492112+01:00",
                        "valid_to": None}
            return {"instrument_id": instrument, "paper_eligible": False,
                    "point_in_time_verified": False, "instrument_identity": identity,
                    "items": items}

        from contextlib import nullcontext
        scenario_policy = {"policy_id": "test-policy", "max_net_debt_age_days": 550,
                           "stop_loss_fraction": 0.1, "scenarios": scenarios}
        def fx(day, *, as_of):
            self.assertEqual(as_of.hour, 13)
            return dict(fx_source="ECB", fx_base="EUR", fx_quote="USD", fx_date=day.isoformat(),
                        fx_rate="1.25", eur_per_unit="0.8", fx_published_at=f"{day}T15:00:00Z",
                        fx_observed_at=f"{day}T15:01:00Z")

        def run_pipeline(cycle_at, report_override=None):
            return run_daily_paper_pipeline(
                universe=UNIVERSE, as_of=cycle_at,
                sec_user_agent="BuffettValue Research contact@example.org",
                cache_dir="/tmp/unused", paper_simulation_only=True,
                ledger_dsn="postgresql://isolated/buffettvalue-paper-test",
                scenario_policy=scenario_policy, risk_policy=RISK_POLICY,
                account_id=account,
                connect_factory=lambda _dsn: nullcontext(connection),
                scan_fn=lambda *args, **kwargs: dict(report_override or report),
                market_reader=market_reader, fx_reader=fx)
        first = run_pipeline(datetime.fromisoformat("2026-12-03T14:10:00+00:00" if delayed else "2026-12-02T14:10:00+00:00"))
        replay_candidate = {**candidate, "signal_at": "2026-12-01T20:01:00+00:00"}
        replay_report = {**report, "as_of": "2026-12-01T20:01:00+00:00",
                         "candidate_signals": [replay_candidate]}
        second = run_pipeline(datetime.fromisoformat("2026-12-03T14:10:00+00:00" if delayed else "2026-12-02T14:10:00+00:00"),
                              report_override=replay_report)
        first_cycle = first["paper_runner"]["cycle"]
        self.assertEqual(first["paper_runner"]["status"], "COMPLETED")
        self.assertEqual(first_cycle["pending"][0]["reason"], "FIRST_POST_SIGNAL_SESSION_NOT_YET_PUBLISHED" if delayed else "NO_POST_SIGNAL_SESSION_AVAILABLE")
        self.assertEqual(first_cycle["fills"], [])
        pending_state = ledger.read_status(account)
        self.assertEqual(pending_state["recent_signals"][0]["status"], "PENDING")
        self.assertEqual(pending_state["trade_count"], 0)
        self.assertEqual(second["paper_runner"]["cycle"]["status"], "DUPLICATE")
        bar_available["enabled"] = publish
        if delayed:
            retry = run_pipeline(datetime.fromisoformat("2026-12-04T14:10:00+00:00"))
            self.assertEqual(retry["paper_runner"]["cycle"]["rejected"][0]["reason"],
                             "FIRST_POST_SIGNAL_SESSION_STALE_NO_BACKFILL")
            status = ledger.read_status(account)
            self.assertEqual(status["trade_count"], 0)
            self.assertEqual(status["recent_signals"][0]["status"], "REJECTED")
            self.assertEqual(retry["paper_runner"]["cycle"]["pending"], [])
            connection.rollback()
            return
        ledger.mark_to_market(account_id=account, valuation_date="2026-12-02",
                              valuation_at="2026-12-02T14:11:00Z", marks=[])
        retry = run_pipeline(datetime.fromisoformat("2026-12-03T14:10:00+00:00"))
        self.assertEqual(ledger.read_status(account)["last_valuation"]["date"], "2026-12-03")
        watch = run_pipeline(datetime.fromisoformat("2026-12-04T14:10:00+00:00"),
                             report_override={**report, "candidate_signals":[]})
        self.assertEqual(ledger.read_status(account)["last_valuation"]["date"], "2026-12-04")
        self.assertEqual(watch["paper_runner"]["cycle"]["pending"][0]["reason"],"EXIT_SIGNAL_AWAITS_NEXT_SESSION")
        self.assertEqual(len(retry["paper_runner"]["cycle"]["fills"]), 1)
        exit_fill = run_daily_paper_cycle(
            {**report, "candidate_signals": []}, ledger=ledger,
            cycle_at=datetime.fromisoformat("2026-12-05T14:10:00+00:00"),
            market_reader=market_reader, fx_reader=fx, account_id=account,
            paper_simulation_only=True, risk_policy=RISK_POLICY)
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


class BuyExpiryCalendar(unittest.TestCase):
    def test_weekend_does_not_replace_an_exchange_close(self):
        from buffettvalue.paper_cycle import _next_execution_bar

        signal = dict(signal_market_date="2026-12-17", mic="XNAS",
                      instrument_id="research", currency="USD")

        def missing(*args, **kwargs):
            self.assertEqual(kwargs["start"].isoformat(), "2026-12-18")
            raise LookupError("unpublished")

        for at in ("2026-12-20T14:10:00+00:00", "2026-12-21T20:59:59+00:00"):
            with self.assertRaisesRegex(LookupError, "unpublished"):
                _next_execution_bar(signal, cycle_at=datetime.fromisoformat(at), market_reader=missing)
        with self.assertRaisesRegex(ValueError, "FIRST_POST_SIGNAL_SESSION_STALE_NO_BACKFILL"):
            _next_execution_bar(signal, cycle_at=datetime.fromisoformat("2026-12-21T21:00:00+00:00"),
                                market_reader=missing)


class ValidityBounds(unittest.TestCase):
    def test_calendar_dates_and_offsets(self):
        from buffettvalue.market_calendar import identity_bound_date
        for raw in ("2026-11-27", "2026-11-27T22:39:03.492112+01:00", "2026-11-27T00:01:00+02:00"):
            self.assertEqual(identity_bound_date(raw).isoformat(), "2026-11-27")
        for raw in (None, "", "2026-11-27T12:00:00", "invalid"):
            with self.assertRaises(ValueError):
                identity_bound_date(raw)

    def test_changed_bound_or_listing_still_rejected(self):
        from buffettvalue.paper_cycle import _quote_for_day
        identity = dict(instrument_id="x", symbol="ADBE", mic="XNAS", currency="USD",
                        provider="yahoo", valid_from="2026-11-27T22:39:03+01:00", valid_to=None)
        for change in (dict(valid_from="2026-11-28"), dict(valid_to="2027-01-01T10:00:00Z"),
                       dict(symbol="OTHER"), dict(mic="XNYS"), dict(valid_to="")):
            doc = dict(instrument_id="x", instrument_identity=identity | change,
                       paper_eligible=False, point_in_time_verified=False, items=[])
            with self.assertRaisesRegex(ValueError, "MKD_CURRENT_IDENTITY_MISMATCH"):
                _quote_for_day(doc, signal=None, signal_market_date="2026-12-16", instrument_id="x",
                               symbol="ADBE", mic="XNAS", currency="USD", identity_valid_from="2026-11-27",
                               identity_valid_to=None, expected_day="2026-12-17",
                               as_of=datetime.fromisoformat("2026-12-18T14:10:00Z"))
