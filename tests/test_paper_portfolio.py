import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

from buffettvalue.paper_portfolio import (
    PostgresPaperLedger, qualify_evidence, size_long_position, simulate_long_cycle,
)
from buffettvalue.fundamentals import fundamental_quality
from buffettvalue.valuation import dcf
from test_fundamentals import synthetic_companyfacts


def evidence(day="2026-12-02", currency="EUR", market_price=10, instrument_id=None):
    instrument_id = str(instrument_id or uuid4())
    result = {
        "provider": "yahoo", "source": "MKD_OBSERVED",
        "instrument_id": instrument_id, "symbol": "TEST", "mic": "XNAS",
        "revision": 1, "market_price": market_price,
        "expected_sessions_after_market": [], "quality_status": "staged_unverified",
        "market_date": day, "signal_market_date": "2026-12-01",
        "signal_at": "2026-12-01T15:00:00Z",
        "published_at": f"{day}T16:00:00Z",
        "first_available_at": f"{day}T16:01:00Z",
        "ingested_at": f"{day}T16:02:00Z",
        "observed_at": f"{day}T16:01:00Z",
        "fundamentals_filed_at": "2026-11-30", "currency": currency,
        "eur_per_unit": 1 if currency == "EUR" else "0.92",
        "open": market_price, "high": market_price, "low": market_price,
        "close": market_price, "volume": 100,
        "identity_valid_from": "2020-01-01", "identity_valid_to": None,
        "warning": "staged_unverified — simulation PAPER uniquement, non certifiée.",
    }
    if currency == "USD":
        result.update({"fx_source": "ECB", "fx_base": "EUR", "fx_quote": "USD",
                       "fx_date": day, "fx_rate": str(1 / 0.92),
                       "fx_published_at": f"{day}T15:00:00Z",
                       "fx_observed_at": f"{day}T15:01:00Z"})
    return result


class PaperPortfolioUnitTests(unittest.TestCase):
    def test_only_staged_fresh_and_published_evidence_is_eligible_for_simulation(self):
        qualify_evidence(evidence(), signal_at="2026-12-01T20:00:00Z",
                         execution_at="2026-12-02T16:05:00Z")
        bad = evidence()
        bad["quality_status"] = "legacy_unverified"
        with self.assertRaisesRegex(ValueError, "staged_unverified"):
            qualify_evidence(bad, signal_at="2026-12-01T20:00:00Z",
                             execution_at="2026-12-02T16:05:00Z")
        bad = evidence()
        bad["fundamentals_filed_at"] = "2026-12-01"
        with self.assertRaisesRegex(ValueError, "before the signal date"):
            qualify_evidence(bad, signal_at="2026-12-01T20:00:00Z",
                             execution_at="2026-12-02T16:05:00Z")

    def test_execution_must_be_after_signal_and_market_not_future_or_stale(self):
        with self.assertRaisesRegex(ValueError, "after the signal"):
            qualify_evidence(evidence(), signal_at="2026-12-02T10:00:00Z",
                             execution_at="2026-12-02T10:00:00Z")
        future = evidence("2026-12-03")
        with self.assertRaisesRegex(ValueError, "future or inconsistent"):
            qualify_evidence(future, signal_at="2026-12-02T10:00:00Z",
                             execution_at="2026-12-02T11:00:00Z")
        stale = evidence("2026-12-01")
        stale["signal_market_date"] = "2026-11-30"
        stale["fundamentals_filed_at"] = "2026-11-29"
        stale["expected_sessions_after_market"] = ["2026-12-02"]
        with self.assertRaisesRegex(ValueError, "stale by the instrument calendar"):
            qualify_evidence(stale, signal_at="2026-11-30T20:00:00Z",
                             execution_at="2026-12-02T21:05:00Z")

    def test_long_size_is_integer_and_capped_by_cash_exposure_and_risk(self):
        quantity = size_long_position(cash_eur=500, equity_eur=500, price=20,
                                      eur_per_unit=1, stop_price=18)
        self.assertIs(type(quantity), int)
        self.assertGreater(quantity, 0)
        self.assertLessEqual(quantity * Decimal("20.02"), Decimal("100.00"))
        self.assertEqual(size_long_position(cash_eur=500, equity_eur=500, price=20,
                                            eur_per_unit=1, stop_price=18,
                                            open_positions=5), 0)

    def test_cycle_fills_only_on_first_later_bar_and_exits_next_bar(self):
        result = simulate_long_cycle(
            signal_at="2026-12-01T21:00:00Z",
            bars=[
                {"date": "2026-12-01", "close": 10},
                {"date": "2026-12-02", "close": 9.5},
                {"date": "2026-12-03", "close": 8.5},
                {"date": "2026-12-04", "close": 8.0},
            ],
            stop_price=9,
        )
        self.assertEqual(result["status"], "CLOSED")
        self.assertEqual(result["entry_date"], "2026-12-02")
        self.assertEqual(result["exit_date"], "2026-12-04")
        self.assertEqual(result["exit_reason"], "STOP")


@unittest.skipUnless(os.getenv("BUFFETT_PAPER_TEST_DSN"), "isolated PostgreSQL DSN not configured")
class PostgresPaperPortfolioTests(unittest.TestCase):
    def test_read_status_is_read_only_and_returns_only_persisted_values(self):
        try:
            import psycopg
        except ImportError:
            self.skipTest("psycopg is not installed")
        connection = psycopg.connect(os.environ["BUFFETT_PAPER_TEST_DSN"])
        self.addCleanup(connection.close)
        ledger = PostgresPaperLedger(connection)
        ledger.initialize()
        account = "status-" + str(uuid4())
        ledger.ensure_account(account)
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM bv_paper_trade WHERE account_id=%s", (account,))
            trades_before = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM bv_paper_valuation WHERE account_id=%s", (account,))
            valuations_before = cur.fetchone()[0]
        connection.commit()

        result = ledger.read_status(account)

        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM bv_paper_trade WHERE account_id=%s", (account,))
            self.assertEqual(cur.fetchone()[0], trades_before)
            cur.execute("SELECT count(*) FROM bv_paper_valuation WHERE account_id=%s", (account,))
            self.assertEqual(cur.fetchone()[0], valuations_before)
            cur.execute("SELECT cash FROM bv_paper_account WHERE account_id=%s", (account,))
            self.assertEqual(str(cur.fetchone()[0]), "500.00000000")
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["cash_eur"], "500.00000000")
        self.assertEqual(result["positions"], [])
        self.assertFalse(result["paper_enabled"])
        self.assertFalse(result["paper_eligible"])

    def test_frozen_SEC_quality_and_DCF_drive_isolated_buy_mark_sell_cycle(self):
        try:
            import psycopg
        except ImportError:
            self.skipTest("psycopg is not installed")
        connection = psycopg.connect(os.environ["BUFFETT_PAPER_TEST_DSN"])
        self.addCleanup(connection.close)
        ledger = PostgresPaperLedger(connection)
        ledger.initialize()
        account = "test-" + str(uuid4())
        instrument = uuid4()
        self.assertEqual(ledger.ensure_account(account)["cash_eur"], "500.00000000")
        self.assertEqual(ledger.ensure_account(account)["cash_eur"], "500.00000000")

        # Synthetic Company Facts are test-only, source-shaped inputs. No
        # runtime scanner or production account can read this fixture.
        fundamentals = fundamental_quality(synthetic_companyfacts(), "2026-12-01")
        self.assertEqual(fundamentals["status"], "AVAILABLE")
        latest = fundamentals["latest"]
        latest_fcf = latest["fcf_margin"] * latest["revenue_usd"]
        model = dcf(latest_fcf, 0.03, 0.10, 0.02, 10, 0, 20, 10)
        strategy = {
            "quality_score": fundamentals["fcf_resilience"]["score"],
            "quality_max_score": fundamentals["fcf_resilience"]["max_score"],
            "dcf_intrinsic_value": model["intrinsic_per_share"],
            "margin_of_safety": str(model["margin_of_safety"]),
            "fundamentals_filed_at": fundamentals["latest"]["filed"],
            "simulation_only": True, "live_execution_authorized": False,
            "warning": "staged_unverified — simulation PAPER uniquement, non certifiée.",
        }
        signal_at = "2026-12-01T20:00:00Z"
        cycle = simulate_long_cycle(
            signal_at=signal_at,
            bars=[{"date": "2026-12-01", "close": 10},
                  {"date": "2026-12-02", "close": 10},
                  {"date": "2026-12-03", "close": 8.5},
                  {"date": "2026-12-04", "close": 8}],
            stop_price=9,
        )
        self.assertEqual((cycle["status"], cycle["entry_date"], cycle["exit_date"]),
                         ("CLOSED", "2026-12-02", "2026-12-04"))
        self.assertEqual(cycle["exit_reason"], "STOP")
        buy_evidence = evidence("2026-12-02", currency="USD", market_price=10, instrument_id=instrument)
        buy_evidence["fundamentals_filed_at"] = strategy["fundamentals_filed_at"]
        with self.assertRaisesRegex(ValueError, "quality-and-DCF"):
            ledger.apply_fill(
                account_id=account, instrument_id=instrument, side="BUY", quantity=Decimal("5.123456"),
                price="10", currency="USD", idempotency_key=account + ":NO-SIGNAL",
                signal_at=signal_at, executed_at="2026-12-02T16:05:00Z",
                stop_price="9", evidence=buy_evidence,
            )
        buy = ledger.apply_fill(
            account_id=account, instrument_id=instrument, side="BUY", quantity=Decimal("5.123456"),
            price="10", currency="USD", idempotency_key=account + ":BUY",
            signal_at=signal_at, executed_at="2026-12-02T16:05:00Z",
            stop_price="9", evidence=buy_evidence, strategy_evidence=strategy,
        )
        self.assertEqual(buy["status"], "RECORDED")
        duplicate = ledger.apply_fill(
            account_id=account, instrument_id=instrument, side="BUY", quantity=Decimal("5.123456"),
            price="10", currency="USD", idempotency_key=account + ":BUY",
            signal_at=signal_at, executed_at="2026-12-02T16:05:00Z",
            stop_price="9", evidence=buy_evidence, strategy_evidence=strategy,
        )
        self.assertEqual(duplicate["status"], "DUPLICATE")
        mark = {
            "instrument_id": str(instrument), "currency": "USD", "price": "8.5",
            "eur_per_unit": "0.92",
            "evidence": evidence("2026-12-03", currency="USD", market_price=8.5,
                                 instrument_id=instrument),
        }
        first_mark = ledger.mark_to_market(
            account_id=account, valuation_date="2026-12-03",
            valuation_at="2026-12-03T21:05:00Z", marks=[mark],
        )
        second_mark = ledger.mark_to_market(
            account_id=account, valuation_date="2026-12-03",
            valuation_at="2026-12-03T21:05:00Z", marks=[mark],
        )
        self.assertEqual(first_mark, second_mark)
        sell_args = dict(
            account_id=account, instrument_id=instrument, side="SELL", quantity=Decimal("5.123456"),
            price="8", currency="USD", idempotency_key=account + ":SELL",
            signal_at="2026-12-03T20:00:00Z", executed_at="2026-12-04T21:05:00Z",
            stop_price=None, evidence=evidence("2026-12-04", currency="USD", market_price=8, instrument_id=instrument),
            exit_reason="STOP",
        )
        part = dict(sell_args, quantity=Decimal("0.123456"), idempotency_key=account+":PART")
        self.assertEqual(ledger.apply_fill(**part)["status"], "RECORDED")
        self.assertEqual(ledger.apply_fill(**part)["status"], "DUPLICATE")
        self.assertEqual(Decimal(ledger.read_status(account)["positions"][0]["quantity"]), 5)
        sell_args["quantity"] = Decimal("5")
        self.assertEqual(ledger.apply_fill(**sell_args)["status"], "RECORDED")
        self.assertEqual(ledger.apply_fill(**sell_args)["status"], "DUPLICATE")
        with connection.cursor() as cur:
            cur.execute("SELECT cash FROM bv_paper_account WHERE account_id=%s", (account,))
            cash = Decimal(cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM bv_paper_trade WHERE account_id=%s", (account,))
            trades = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM bv_paper_position WHERE account_id=%s", (account,))
            positions = cur.fetchone()[0]
        self.assertEqual(trades, 3)
        self.assertEqual(positions, 0)
        self.assertLess(cash, Decimal("500"))

    def test_concurrent_duplicate_buy_has_one_persistent_fill(self):
        import psycopg
        dsn = os.environ["BUFFETT_PAPER_TEST_DSN"]
        account = "race-" + str(uuid4())
        instrument = uuid4()
        with psycopg.connect(dsn) as setup:
            ledger = PostgresPaperLedger(setup)
            ledger.initialize()
            ledger.ensure_account(account)

        def call_fill():
            with psycopg.connect(dsn) as conn:
                return PostgresPaperLedger(conn).apply_fill(
                    account_id=account, instrument_id=instrument, side="BUY", quantity=Decimal("5.123456"),
                    price="10", currency="EUR", idempotency_key=account + ":BUY",
                    signal_at="2026-12-01T20:00:00Z", executed_at="2026-12-02T16:05:00Z",
                    stop_price="9", evidence=evidence(instrument_id=instrument), strategy_evidence={
                        "quality_score": 5, "quality_max_score": 6,
                        "dcf_intrinsic_value": 20, "margin_of_safety": "0.5",
                        "fundamentals_filed_at": "2026-11-30",
                        "simulation_only": True, "live_execution_authorized": False,
                        "warning": "staged_unverified — simulation PAPER uniquement, non certifiée.",
                    },
                )["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _i: call_fill(), range(2)))
        self.assertCountEqual(outcomes, ["RECORDED", "DUPLICATE"])
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM bv_paper_trade WHERE account_id=%s", (account,))
                self.assertEqual(cur.fetchone()[0], 1)
                cur.execute("SELECT cash FROM bv_paper_account WHERE account_id=%s", (account,))
                self.assertLess(Decimal(cur.fetchone()[0]), Decimal("500"))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.getenv("BUFFETT_PAPER_TEST_DSN"), "isolated PostgreSQL DSN not configured")
class PaperPrecisionTests(unittest.TestCase):
    def test_integer_schema_blocks_cycle_and_migrates_twice(self):
        import psycopg
        from pathlib import Path
        migration = (Path(__file__).resolve().parents[1] / "deploy/sql/paper_precision.sql").read_text()
        with psycopg.connect(os.environ["BUFFETT_PAPER_TEST_DSN"], autocommit=True) as db:
            db.execute("SET search_path = pg_temp")
            for sql in PostgresPaperLedger.DDL:
                db.execute(sql.replace("CREATE TABLE", "CREATE TEMP TABLE")
                           .replace("NUMERIC(25,6)", "BIGINT").replace("NUMERIC(24,8)", "NUMERIC(18,2)"))
            ledger = PostgresPaperLedger(db)
            ledger.ensure_account("isolated")
            with self.assertRaisesRegex(ValueError, "precision migration"):
                ledger.initialize()
            for _ in range(2):
                db.execute(migration)
                ledger.initialize()
                self.assertEqual(ledger.ensure_account("isolated")["cash_eur"], "500.00000000")
