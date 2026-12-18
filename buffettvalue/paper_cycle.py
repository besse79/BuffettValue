"""Explicitly enabled staged_unverified PAPER-cycle orchestration.

This module accepts a caller-supplied isolated ledger connection and read-only
market/FX readers. It has no broker path. Simulation is disabled unless the
caller passes ``paper_simulation_only=True``.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json

from .market_calendar import expected_sessions, identity_contains, identity_bound_date
from .paper_portfolio import (
    INITIAL_CASH_EUR, MAX_POSITIONS, MAX_POSITION_EQUITY_FRACTION,
    MAX_TRADE_RISK_FRACTION, PostgresPaperLedger, size_long_position,
)
from .valuation import evaluate_dcf_scenarios

PAPER_ACCOUNT_ID = "buffettvalue-paper-500-eur"
PAPER_WARNING = "staged_unverified — simulation PAPER uniquement, non certifiée."


def validate_risk_policy(policy):
    """Require explicit risk limits bounded by the ledger's existing caps."""
    required = {"policy_id", "stop_loss_fraction", "max_positions",
                "max_trade_risk_fraction", "max_position_equity_fraction"}
    if not isinstance(policy, dict) or set(policy) != required:
        raise ValueError("PAPER_RISK_POLICY_REQUIRED_FIELDS_INVALID")
    if not isinstance(policy["policy_id"], str) or not policy["policy_id"].strip():
        raise ValueError("PAPER_RISK_POLICY_ID_REQUIRED")
    raw_numbers = (policy["stop_loss_fraction"], policy["max_trade_risk_fraction"],
                   policy["max_position_equity_fraction"])
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           for value in raw_numbers):
        raise ValueError("PAPER_RISK_POLICY_NUMERIC_LIMITS_REQUIRED")
    stop = Decimal(str(policy["stop_loss_fraction"]))
    risk = Decimal(str(policy["max_trade_risk_fraction"]))
    exposure = Decimal(str(policy["max_position_equity_fraction"]))
    if (not all(value.is_finite() for value in (stop, risk, exposure))
            or not Decimal(0) < stop < Decimal(1)
            or not Decimal(0) < risk <= MAX_TRADE_RISK_FRACTION
            or not Decimal(0) < exposure <= MAX_POSITION_EQUITY_FRACTION
            or type(policy["max_positions"]) is not int
            or not 1 <= policy["max_positions"] <= MAX_POSITIONS):
        raise ValueError("PAPER_RISK_POLICY_OUTSIDE_LEDGER_LIMITS")
    return {**policy, "stop_loss_fraction": stop,
            "max_trade_risk_fraction": risk,
            "max_position_equity_fraction": exposure}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _instant(value):
    if not isinstance(value, str):
        raise ValueError("ISO timestamp required")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return result


def _quote_for_day(doc, *, signal, signal_market_date, instrument_id, symbol,
                   mic, currency, identity_valid_from, identity_valid_to,
                   expected_day, as_of):
    if (not isinstance(doc, dict) or doc.get("instrument_id") != instrument_id
            or doc.get("paper_eligible") is not False
            or doc.get("point_in_time_verified") is not False):
        raise ValueError("MKD_OBSERVATION_PROVENANCE_INVALID")
    identity = doc.get("instrument_identity")
    # MKD returns timezone-aware validity instants, whereas the scanner
    # stores calendar dates. Compare the same [start, end) bounds on both paths.
    try:
        start = identity_bound_date(identity.get("valid_from")).isoformat()
        end = (identity_bound_date(identity["valid_to"]).isoformat()
               if identity.get("valid_to") is not None else None)
    except (ValueError, AttributeError):
        raise ValueError("MKD_CURRENT_IDENTITY_MISMATCH") from None
    if (not isinstance(identity, dict) or identity.get("instrument_id") != instrument_id
            or identity.get("symbol", "").upper() != symbol.upper()
            or identity.get("mic", "").upper() != mic.upper()
            or identity.get("currency") != currency
            or identity.get("provider", "").lower() != "yahoo"
            or start != identity_valid_from
            or end != identity_valid_to):
        raise ValueError("MKD_CURRENT_IDENTITY_MISMATCH")
    day = date.fromisoformat(expected_day)
    valid_from = date.fromisoformat(identity_valid_from)
    valid_to = date.fromisoformat(identity_valid_to) if identity_valid_to else None
    if not identity_contains(day, valid_from, valid_to):
        raise ValueError("MKD_BAR_OUTSIDE_IDENTITY_VALIDITY")
    if not identity_contains(as_of.astimezone(timezone.utc).date(), valid_from, valid_to):
        raise ValueError("MKD_IDENTITY_NOT_CURRENT_AT_EXECUTION")
    rows = [row for row in doc.get("items", []) if row.get("date") == expected_day]
    if not rows:
        raise LookupError("FIRST_POST_SIGNAL_SESSION_NOT_YET_PUBLISHED")
    if len(rows) != 1:
        raise ValueError("MKD_EXPECTED_SESSION_BAR_AMBIGUOUS")
    row = rows[0]
    required = ("open", "high", "low", "close", "volume", "currency", "provider",
                "revision", "quality_status", "published_at", "first_available_at",
                "ingested_at", "observed_at")
    if any(key not in row for key in required):
        raise ValueError("MKD_OHLCV_PROVENANCE_INCOMPLETE")
    if (row["provider"] != identity["provider"] or row["currency"] != currency
            or row["quality_status"] != "staged_unverified"
            or type(row["revision"]) is not int or row["revision"] < 1
            or type(row["volume"]) is not int or row["volume"] < 0):
        raise ValueError("MKD_BAR_QUALITY_OR_REVISION_INVALID")
    prices = [Decimal(str(row[key])) for key in ("open", "high", "low", "close")]
    if (any(not value.is_finite() or value <= 0 for value in prices)
            or prices[1] < max(prices) or prices[2] > min(prices)):
        raise ValueError("MKD_OHLC_INVALID")
    published = _instant(row["published_at"])
    first_available = _instant(row["first_available_at"])
    ingested = _instant(row["ingested_at"])
    observed = _instant(row["observed_at"])
    if (published > first_available or observed != first_available
            or first_available <= signal or first_available > as_of
            or ingested < first_available or ingested > as_of or observed.date() < day):
        raise ValueError("MKD_BAR_TIME_INVALID_OR_NOT_POST_SIGNAL")
    return row


def _market_evidence(signal, row, *, execution_at, fx_reader,
                     signal_at=None, signal_market_date=None):
    market_day = date.fromisoformat(row["date"])
    execution_utc = execution_at.astimezone(timezone.utc)
    decision = _instant(signal_at or signal["signal_at"])
    if expected_sessions(signal["mic"].upper(), market_day, market_day, as_of=decision):
        raise ValueError("PAPER_DECISION_AFTER_SESSION_CLOSE")
    if not expected_sessions(signal["mic"].upper(), market_day, market_day,
                             as_of=_instant(row["published_at"])):
        raise ValueError("PAPER_PUBLICATION_BEFORE_SESSION_CLOSE")
    sessions = (expected_sessions(
        signal["mic"].upper(), market_day + timedelta(days=1), execution_utc.date(),
        as_of=execution_utc) if market_day < execution_utc.date() else [])
    fx = {"eur_per_unit": "1"} if signal["currency"] == "EUR" else fx_reader(
        market_day, as_of=_instant(row["first_available_at"]))
    evidence = {
        "provider": row["provider"], "source": "MKD_OBSERVED",
        "instrument_id": signal["instrument_id"], "symbol": signal["symbol"],
        "mic": signal["mic"].upper(), "currency": signal["currency"],
        "revision": row["revision"], "quality_status": row["quality_status"],
        "market_date": row["date"],
        "signal_market_date": signal_market_date or signal["signal_market_date"],
        "signal_at": signal_at or signal["signal_at"],
        "published_at": row["published_at"],
        "first_available_at": row["first_available_at"],
        "ingested_at": row["ingested_at"], "observed_at": row["observed_at"],
        "fundamentals_filed_at": signal["fundamentals_filed_at"],
        "open": row["open"], "high": row["high"], "low": row["low"],
        "close": row["close"], "volume": row["volume"],
        "market_price": row["close"],
        "identity_valid_from": signal["identity_valid_from"],
        "identity_valid_to": signal.get("identity_valid_to"),
        "expected_sessions_after_market": [day.isoformat() for day in sessions],
        "eur_per_unit": fx["eur_per_unit"], "warning": PAPER_WARNING,
        "signal_key": signal["signal_key"], "simulation_only": True,
        "paper_eligible": False, "live_execution_authorized": False,
    }
    if signal["currency"] == "USD":
        for key in ("fx_source", "fx_base", "fx_quote", "fx_date", "fx_rate",
                    "fx_published_at", "fx_observed_at"):
            if key not in fx:
                raise ValueError("USD PAPER requires complete ECB FX provenance")
            evidence[key] = fx[key]
        if _instant(fx["fx_observed_at"]) > execution_at:
            raise ValueError("ECB FX was not available at the first market price")
    return evidence


def _next_execution_bar(signal, *, cycle_at, market_reader):
    signal_day = date.fromisoformat(signal["signal_market_date"])
    start = signal_day + timedelta(days=1)
    end = cycle_at.astimezone(timezone.utc).date() - timedelta(days=1)
    if start > end:
        return None, None
    sessions = expected_sessions(signal["mic"].upper(), start, end, as_of=cycle_at)
    if not sessions:
        return None, None
    first_day = sessions[0]
    # The next completed exchange session expires a BUY even if the vendor
    # never publishes the first bar. A holiday or an open session does not.
    cycle_day = cycle_at.astimezone(timezone.utc).date()
    if expected_sessions(signal["mic"].upper(), first_day + timedelta(days=1),
                         cycle_day, as_of=cycle_at):
        raise ValueError("FIRST_POST_SIGNAL_SESSION_STALE_NO_BACKFILL")
    doc = market_reader(signal["instrument_id"], currency=signal["currency"],
                        mic=signal["mic"].upper(), start=first_day, end=first_day,
                        as_of=cycle_at)
    row = _quote_for_day(
        doc, signal=_instant(signal["signal_at"]), signal_market_date=signal["signal_market_date"],
        instrument_id=signal["instrument_id"], symbol=signal["symbol"],
        mic=signal["mic"], currency=signal["currency"],
        identity_valid_from=signal["identity_valid_from"],
        identity_valid_to=signal.get("identity_valid_to"),
        expected_day=first_day.isoformat(), as_of=cycle_at)
    return doc, row


class ScenarioEvidenceError(ValueError):
    """Safe classification only. Never include a payload in runner diagnostics."""


def _recheck_scenarios(candidate):
    """Rebuild the scanner's input and verify every reported result before persistence."""
    assumptions = {"growth", "discount", "terminal_growth", "years"}
    outputs = {"name", "assumptions", "intrinsic_per_share", "margin_of_safety",
               "terminal_share_of_enterprise_value"}
    supplied = candidate.get("scenarios")
    if not isinstance(supplied, list) or not 1 <= len(supplied) <= 10:
        raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_FORMAT_INVALID")
    inputs = []
    nested = isinstance(supplied[0], dict) and "assumptions" in supplied[0]
    for scenario in supplied:
        if not isinstance(scenario, dict):
            raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_FORMAT_INVALID")
        if nested:
            params = scenario.get("assumptions")
            if set(scenario) != outputs or not isinstance(params, dict) or set(params) != assumptions:
                raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_FORMAT_INVALID")
            inputs.append(dict(name=scenario["name"], **params))
        elif set(scenario) == assumptions | {"name"}:
            # Explicit input-only candidates predate the scanner's result envelope.
            inputs.append(scenario)
        else:
            raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_FORMAT_INVALID")
    try:
        evaluated = evaluate_dcf_scenarios(
            filed_inputs=candidate.get("filed_inputs"), price=candidate.get("reference_price"),
            quality_score=candidate.get("quality_score"), quality_max_score=candidate.get("quality_max_score"),
            sec_cutoff=candidate.get("sec_cutoff"), signal_at=candidate.get("signal_at"),
            scenarios=inputs)
        if nested and _json(evaluated["scenarios"]) != _json(supplied):
            raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_OUTPUT_MISMATCH")
    except ScenarioEvidenceError:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise ScenarioEvidenceError("PAPER_DCF_SCENARIO_RECALCULATION_FAILED") from exc
    return evaluated


def run_daily_paper_cycle(report, *, ledger: PostgresPaperLedger, cycle_at,
                          market_reader, fx_reader,
                          account_id=PAPER_ACCOUNT_ID,
                          paper_simulation_only=False, risk_policy=None):
    """Persist candidates and simulate first-post-signal fills when explicitly enabled.

    Disabled calls are read-only and do not initialize schema or accounts. When
    enabled, all schema/account/signal/fill/cycle writes share the supplied
    PostgreSQL transaction. There is intentionally no broker argument or path.
    """
    if type(paper_simulation_only) is not bool:
        raise ValueError("paper_simulation_only must be an explicit boolean")
    if paper_simulation_only is False:
        return {"status": "DISABLED", "mode": "RESEARCH_ONLY",
                "paper_enabled": False, "paper_eligible": False,
                "live_execution_authorized": False,
                "persistent_warning": PAPER_WARNING}
    validated_risk = validate_risk_policy(risk_policy)
    if (not isinstance(cycle_at, datetime) or cycle_at.tzinfo is None
            or cycle_at.utcoffset() is None):
        raise ValueError("cycle_at must be timezone aware")
    if (not isinstance(report, dict) or report.get("paper", {}).get("live_execution_authorized") is not False
            or not isinstance(report.get("candidate_signals"), list)):
        raise ValueError("research report and explicit fail-closed candidate list are required")
    if not isinstance(account_id, str) or not account_id.startswith("buffettvalue-paper-"):
        raise ValueError("PAPER account must be isolated under the BuffettValue namespace")
    cycle_day = cycle_at.astimezone(timezone.utc).date()
    candidates = report["candidate_signals"]
    risk_evidence = {
        "policy_id": validated_risk["policy_id"],
        "stop_loss_fraction": str(validated_risk["stop_loss_fraction"]),
        "max_positions": validated_risk["max_positions"],
        "max_trade_risk_fraction": str(validated_risk["max_trade_risk_fraction"]),
        "max_position_equity_fraction": str(validated_risk["max_position_equity_fraction"]),
    }
    stable_candidates = []
    for candidate in candidates:
        stable = dict(candidate) if isinstance(candidate, dict) else candidate
        if isinstance(stable, dict):
            stable.pop("signal_at", None)
        stable_candidates.append(stable)
    cycle_input = {"candidate_signals": stable_candidates,
                   "cycle_date": cycle_day.isoformat(), "risk_policy": risk_evidence}
    input_hash = sha256(_json(cycle_input).encode("utf-8")).hexdigest()
    warning = report.get("persistent_warning", "")
    if "staged_unverified" not in warning:
        raise ValueError("research report must preserve the staged_unverified warning")

    ledger.initialize()
    connection = ledger.connection
    with connection.transaction():
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (account_id,))
            cur.execute("SELECT input_hash,result FROM bv_paper_cycle WHERE account_id=%s AND cycle_date=%s",
                        (account_id, cycle_day))
            previous = cur.fetchone()
            if previous:
                if previous[0] != input_hash:
                    raise ValueError("PAPER_CYCLE_ALREADY_RECORDED_WITH_DIFFERENT_INPUT")
                result = previous[1]
                result["status"] = "DUPLICATE"
                return result
        ledger.ensure_account(account_id)
        with connection.cursor() as cur:
            for candidate in candidates:
                if (not isinstance(candidate, dict) or candidate.get("side") != "BUY"
                        or candidate.get("status") != "CANDIDATE"
                        or candidate.get("simulation_only") is not True
                        or candidate.get("paper_eligible") is not False
                        or candidate.get("live_execution_authorized") is not False
                        or PAPER_WARNING.split(" — ")[0] not in candidate.get("warning", "")):
                    raise ValueError("candidate signal is not a staged PAPER-only signal")
                signal_key = candidate.get("signal_key")
                if not isinstance(signal_key, str) or len(signal_key) != 64:
                    raise ValueError("candidate signal requires deterministic SHA-256 key")
                identity = (f"{candidate.get('instrument_id')}|"
                            f"{candidate.get('signal_market_date')}|"
                            f"{candidate.get('policy_id')}|DCF_BUY")
                if sha256(identity.encode("utf-8")).hexdigest() != signal_key:
                    raise ValueError("PAPER_SIGNAL_KEY_DOES_NOT_MATCH_CANDIDATE")
                signal_evidence = candidate.get("market_evidence")
                if (candidate.get("source") != "MKD_OBSERVED"
                        or candidate.get("currency") not in ("EUR", "USD")
                        or not isinstance(signal_evidence, dict)
                        or candidate.get("provider") != "yahoo"):
                    raise ValueError("PAPER_CANDIDATE_MARKET_PROVENANCE_INCOMPLETE")
                try:
                    signal_time = _instant(candidate["signal_at"])
                    available = _instant(signal_evidence["first_available_at"])
                    published = _instant(signal_evidence["published_at"])
                    observed = _instant(signal_evidence["observed_at"])
                except (KeyError, ValueError, TypeError) as exc:
                    raise ValueError("PAPER_CANDIDATE_MARKET_TIMESTAMPS_INCOMPLETE") from exc
                if (signal_evidence.get("source") != "MKD_OBSERVED"
                        or signal_evidence.get("instrument_id") != candidate.get("instrument_id")
                        or signal_evidence.get("date") != candidate.get("signal_market_date")
                        or signal_evidence.get("symbol", "").upper() != candidate.get("symbol", "").upper()
                        or signal_evidence.get("mic", "").upper() != candidate.get("mic", "").upper()
                        or signal_evidence.get("currency") != candidate.get("currency")
                        or signal_evidence.get("provider", "").lower() != "yahoo"
                        or signal_evidence.get("quality_status") != "staged_unverified"
                        or type(signal_evidence.get("revision")) is not int
                        or signal_evidence["revision"] < 1
                        or Decimal(str(signal_evidence.get("close"))) != Decimal(str(candidate.get("reference_price")))
                        or published > available or observed != available or available > signal_time
                        or _instant(signal_evidence.get("ingested_at")) > signal_time):
                    raise ValueError("PAPER_CANDIDATE_MARKET_PROVENANCE_INVALID")
                evaluated = _recheck_scenarios(candidate)
                expected_intrinsic = min(
                    row["intrinsic_per_share"] for row in evaluated["scenarios"])
                if (evaluated.get("status") != "RESEARCH_GATES_PASSED"
                        or Decimal(str(candidate.get("dcf_intrinsic_value"))) != Decimal(str(expected_intrinsic))
                        or candidate.get("fundamentals_filed_at") != max(
                            fact["filed_at"] for fact in evaluated["filed_inputs"].values())):
                    raise ValueError("PAPER_CANDIDATE_DCF_EVIDENCE_OR_GATES_INVALID")
                cur.execute("""INSERT INTO bv_paper_signal
                    (account_id,signal_key,instrument_id,side,signal_at,status,payload)
                    VALUES (%s,%s,%s,'BUY',%s,'PENDING',%s::jsonb)
                    ON CONFLICT(account_id,signal_key) DO NOTHING""",
                    (account_id, signal_key, candidate["instrument_id"], candidate["signal_at"],
                     _json(candidate)))
                cur.execute("SELECT payload FROM bv_paper_signal WHERE account_id=%s AND signal_key=%s",
                            (account_id, signal_key))
                stored = cur.fetchone()[0]
                stored_stable = dict(stored)
                candidate_stable = dict(candidate)
                stored_stable.pop("signal_at", None)
                candidate_stable.pop("signal_at", None)
                if _json(stored_stable) != _json(candidate_stable):
                    raise ValueError("PAPER_SIGNAL_IDEMPOTENCY_CONFLICT")

        result = {"status": "COMPLETED", "mode": "PAPER_SIMULATION_ONLY",
                  "paper_enabled": True, "paper_eligible": False,
                  "live_execution_authorized": False, "account_id": account_id,
                  "cycle_date": cycle_day.isoformat(), "fills": [], "pending": [],
                  "rejected": [], "risk_policy": risk_evidence,
                  "persistent_warning": PAPER_WARNING}

        marks = []
        position_blocked = _monitor_positions(marks,
            connection, ledger, account_id=account_id, cycle_at=cycle_at,
            market_reader=market_reader, fx_reader=fx_reader, result=result)

        with connection.cursor() as cur:
            cur.execute("""SELECT signal_key,payload FROM bv_paper_signal
                WHERE account_id=%s AND side='BUY' AND status='PENDING'
                ORDER BY signal_at,signal_key""", (account_id,))
            pending = cur.fetchall()

        for signal_key, candidate in pending:
            if position_blocked:
                result["pending"].append({"signal_key": signal_key,
                                          "reason": "OPEN_POSITION_DATA_QUALITY_BLOCK"})
                continue
            if candidate.get("stop_loss_fraction") is None:
                reason = "PAPER_STOP_POLICY_NOT_CONFIGURED"
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            fraction = validated_risk["stop_loss_fraction"]
            if Decimal(str(candidate.get("stop_loss_fraction"))) != fraction:
                reason = "PAPER_STOP_POLICY_MISMATCH"
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            if not fraction.is_finite() or fraction <= 0 or fraction >= 1:
                reason = "PAPER_STOP_POLICY_INVALID"
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            with connection.cursor() as cur:
                cur.execute("SELECT 1 FROM bv_paper_position WHERE account_id=%s AND instrument_id=%s",
                            (account_id, candidate["instrument_id"]))
                if cur.fetchone():
                    reason = "PAPER_POSITION_ALREADY_OPEN"
                    _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                    result["rejected"].append({"signal_key": signal_key, "reason": reason})
                    continue
            try:
                _, quote = _next_execution_bar(candidate, cycle_at=cycle_at,
                                               market_reader=market_reader)
            except LookupError as exc:
                result["pending"].append({"signal_key": signal_key, "reason": str(exc)})
                continue
            except ValueError as exc:
                reason = str(exc)
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            if quote is None:
                result["pending"].append({"signal_key": signal_key,
                                          "reason": "NO_POST_SIGNAL_SESSION_AVAILABLE"})
                continue
            execution_at = cycle_at
            intrinsic = Decimal(str(candidate["dcf_intrinsic_value"]))
            price = Decimal(str(quote["close"]))
            margin = (intrinsic - price) / intrinsic if intrinsic > 0 else Decimal("-1")
            if margin < Decimal("0.25"):
                reason = "PAPER_EXECUTION_MARGIN_OF_SAFETY_BELOW_25_PERCENT"
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            try:
                evidence = _market_evidence(candidate, quote, execution_at=execution_at,
                                            fx_reader=fx_reader)
            except (KeyError, ValueError, TypeError) as exc:
                reason = "PAPER_FILL_EVIDENCE_INVALID:" + str(exc)
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            stop_price = price * (1 - fraction)
            with connection.cursor() as cur:
                cur.execute("SELECT cash FROM bv_paper_account WHERE account_id=%s FOR UPDATE", (account_id,))
                cash = Decimal(cur.fetchone()[0])
                cur.execute("""SELECT COALESCE(sum(quantity*entry_price*eur_per_unit),0),count(*)
                    FROM bv_paper_position WHERE account_id=%s""", (account_id,))
                invested, open_positions = cur.fetchone()
                equity = cash + Decimal(invested)
            quantity = size_long_position(fractional=True,
                cash_eur=cash, equity_eur=equity, price=price,
                eur_per_unit=evidence["eur_per_unit"], stop_price=stop_price,
                open_positions=int(open_positions),
                max_positions=validated_risk["max_positions"],
                risk_fraction=validated_risk["max_trade_risk_fraction"],
                exposure_fraction=validated_risk["max_position_equity_fraction"])
            if quantity <= 0:
                reason = "PAPER_POSITION_SIZE_ZERO_UNDER_CASH_OR_RISK_LIMITS"
                _set_signal_status(connection, account_id, signal_key, "REJECTED", reason)
                result["rejected"].append({"signal_key": signal_key, "reason": reason})
                continue
            strategy = {
                "quality_score": candidate["quality_score"],
                "quality_max_score": candidate["quality_max_score"],
                "dcf_intrinsic_value": str(intrinsic),
                "margin_of_safety": str(margin),
                "fundamentals_filed_at": candidate["fundamentals_filed_at"],
                "filed_inputs": candidate["filed_inputs"],
                "scenarios": candidate["scenarios"],
                "policy_id": candidate["policy_id"],
                "risk_policy": risk_evidence,
                "simulation_only": True, "live_execution_authorized": False,
                "warning": PAPER_WARNING,
            }
            fill = ledger.apply_fill(
                account_id=account_id, instrument_id=candidate["instrument_id"],
                side="BUY", quantity=quantity, price=price, currency=candidate["currency"],
                idempotency_key=f"{account_id}:BUY:{signal_key}",
                signal_at=candidate["signal_at"], executed_at=execution_at.isoformat(),
                stop_price=stop_price, evidence=evidence, strategy_evidence=strategy)
            marks.append(dict(instrument_id=candidate["instrument_id"], currency=candidate["currency"],
                              price=quote["close"], eur_per_unit=evidence["eur_per_unit"], evidence=evidence))
            _set_signal_status(connection, account_id, signal_key, "EXECUTED", None)
            result["fills"].append({"signal_key": signal_key, "side": "BUY",
                                   "quantity": str(quantity), "execution_date": quote["date"],
                                   "fill": fill, "warning": PAPER_WARNING})

        if marks and not position_blocked:
            ledger.mark_to_market(account_id=account_id, valuation_date=cycle_day.isoformat(),
                                  valuation_at=cycle_at.astimezone(timezone.utc).isoformat(), marks=marks)
        result["candidate_count"] = len(candidates)
        result["pending_count"] = len(result["pending"])
        result["rejected_count"] = len(result["rejected"])
        result_json = _json(result)
        with connection.cursor() as cur:
            cur.execute("""INSERT INTO bv_paper_cycle(account_id,cycle_date,input_hash,result)
                VALUES (%s,%s,%s,%s::jsonb)""",
                (account_id, cycle_day, input_hash, result_json))
        return result


def _set_signal_status(connection, account_id, signal_key, status, reason):
    with connection.cursor() as cur:
        cur.execute("""UPDATE bv_paper_signal SET status=%s,reason=%s,updated_at=now()
            WHERE account_id=%s AND signal_key=%s""",
            (status, reason, account_id, signal_key))


def _monitor_positions(marks, connection, ledger, *, account_id, cycle_at,
                       market_reader, fx_reader, result):
    cycle_end = cycle_at.astimezone(timezone.utc).date() - timedelta(days=1)
    with connection.cursor() as cur:
        cur.execute("""SELECT evidence FROM bv_paper_valuation WHERE account_id=%s
                       ORDER BY valuation_date DESC LIMIT 1""", (account_id,))
        previous = cur.fetchone()
        last_marks = {m["instrument_id"]: m for m in (previous[0] if previous else [])}
        cur.execute("""SELECT instrument_id,currency,quantity,stop_price,opened_at,evidence
            FROM bv_paper_position WHERE account_id=%s ORDER BY instrument_id""", (account_id,))
        positions = cur.fetchall()
    if not positions:
        return False
    blocked = False
    for instrument, currency, quantity, stop_price, opened_at, stored_evidence in positions:
        market_origin = stored_evidence.get("market", {})
        strategy = stored_evidence.get("strategy", {})
        signal = {
            "instrument_id": str(instrument), "symbol": market_origin.get("symbol"),
            "mic": market_origin.get("mic"), "currency": currency,
            "identity_valid_from": market_origin.get("identity_valid_from"),
            "identity_valid_to": market_origin.get("identity_valid_to"),
            "signal_market_date": market_origin.get("signal_market_date"),
            "signal_at": market_origin.get("signal_at"),
            "fundamentals_filed_at": strategy.get("fundamentals_filed_at"),
            "signal_key": market_origin.get("signal_key", "position"),
        }
        if any(not signal.get(key) for key in (
                "symbol", "mic", "identity_valid_from", "signal_market_date",
                "signal_at", "fundamentals_filed_at")):
            blocked = True
            result["rejected"].append({"instrument_id": str(instrument),
                                       "reason": "PAPER_POSITION_PROVENANCE_INCOMPLETE"})
            continue
        with connection.cursor() as cur:
            cur.execute("""SELECT signal_key,payload FROM bv_paper_signal
                WHERE account_id=%s AND instrument_id=%s AND side='SELL' AND status='PENDING'
                ORDER BY signal_at DESC LIMIT 1""", (account_id, instrument))
            pending_exit = cur.fetchone()
        # Publication and accounting dates may follow the actual MIC session.
        last = last_marks.get(str(instrument))
        entry_day = date.fromisoformat(market_origin["market_date"])
        last_day = max(entry_day, date.fromisoformat(last["evidence"]["market_date"]) if last else entry_day)
        start = last_day + timedelta(days=1)
        sessions = (expected_sessions(signal["mic"].upper(), start, cycle_end, as_of=cycle_at)
                    if start <= cycle_end else [])
        if not sessions:
            if not last:
                raise ValueError("open position without prior mark")
            marks.append(last)
            continue
        try:
            doc = market_reader(signal["instrument_id"], currency=currency,
                                mic=signal["mic"].upper(), start=start, end=cycle_end,
                                as_of=cycle_at)
            day_rows = {row.get("date"): row for row in doc.get("items", [])}
            if len(day_rows) != len(doc.get("items", [])) or any(day.isoformat() not in day_rows for day in sessions):
                raise ValueError("PAPER_POSITION_EXPECTED_SESSION_MISSING_OR_AMBIGUOUS")
            for day in sessions:
                _quote_for_day(
                    doc, signal=_instant(signal["signal_at"]),
                    signal_market_date=signal["signal_market_date"],
                    instrument_id=signal["instrument_id"], symbol=signal["symbol"],
                    mic=signal["mic"], currency=currency,
                    identity_valid_from=signal["identity_valid_from"],
                    identity_valid_to=signal["identity_valid_to"],
                    expected_day=day.isoformat(), as_of=cycle_at)
        except (ValueError, KeyError, TypeError) as exc:
            blocked = True
            result["rejected"].append({"instrument_id": str(instrument), "reason": str(exc)})
            continue

        if pending_exit:
            exit_key, exit_signal = pending_exit
            trigger_day = date.fromisoformat(exit_signal["trigger_date"])
            next_days = [day for day in sessions if day > trigger_day]
            if next_days:
                fill_day = next_days[0]
                fill_quote = day_rows[fill_day.isoformat()]
                trigger_at = _instant(exit_signal["signal_at"])
                execution_at = cycle_at
                try:
                    evidence = _market_evidence(
                        signal, fill_quote, execution_at=execution_at, fx_reader=fx_reader,
                        signal_at=trigger_at.isoformat(), signal_market_date=trigger_day.isoformat())
                    fill = ledger.apply_fill(
                        account_id=account_id, instrument_id=instrument, side="SELL",
                        quantity=quantity, price=fill_quote["close"], currency=currency,
                        idempotency_key=f"{account_id}:SELL:{instrument}:{exit_signal['exit_reason']}:{trigger_day.isoformat()}",
                        signal_at=trigger_at.isoformat(), executed_at=execution_at.isoformat(),
                        stop_price=None, evidence=evidence, exit_reason=exit_signal["exit_reason"])
                    _set_signal_status(connection, account_id, exit_key, "EXECUTED", None)
                except (ValueError, KeyError, TypeError) as exc:
                    blocked = True
                    result["rejected"].append({"instrument_id": str(instrument),
                                               "reason": "PAPER_EXIT_EVIDENCE_INVALID:" + str(exc)})
                    continue
                result["fills"].append({"instrument_id": str(instrument), "side": "SELL",
                                       "quantity": str(quantity), "exit_reason": exit_signal["exit_reason"],
                                       "execution_date": fill_quote["date"], "fill": fill,
                                       "warning": PAPER_WARNING})
                continue
        trigger_index, exit_reason = None, None
        for index, day in enumerate(sessions):
            quote = day_rows[day.isoformat()]
            close = Decimal(str(quote["close"]))
            if close <= Decimal(stop_price):
                trigger_index, exit_reason = index, "STOP"
                break
            intrinsic = Decimal(str(strategy.get("dcf_intrinsic_value", "0")))
            if intrinsic > 0 and close >= intrinsic:
                trigger_index, exit_reason = index, "VALUATION_CONVERGENCE"
                break
        if trigger_index is not None and trigger_index + 1 >= len(sessions):
            trigger_day = sessions[trigger_index]
            trigger_quote = day_rows[trigger_day.isoformat()]
            trigger_at = cycle_at
            exit_payload = {"instrument_id": str(instrument), "side": "SELL",
                            "trigger_date": trigger_day.isoformat(),
                            "signal_at": trigger_at.isoformat(),
                            "exit_reason": exit_reason, "warning": PAPER_WARNING,
                            "simulation_only": True, "paper_eligible": False,
                            "live_execution_authorized": False}
            exit_key = sha256(
                f"{account_id}|{instrument}|{exit_reason}|{trigger_day.isoformat()}".encode()).hexdigest()
            with connection.cursor() as cur:
                cur.execute("""INSERT INTO bv_paper_signal
                    (account_id,signal_key,instrument_id,side,signal_at,status,payload)
                    VALUES (%s,%s,%s,'SELL',%s,'PENDING',%s::jsonb)
                    ON CONFLICT(account_id,signal_key) DO NOTHING""",
                    (account_id, exit_key, instrument, trigger_at.isoformat(), _json(exit_payload)))
            result["pending"].append({"instrument_id": str(instrument),
                                      "reason": "EXIT_SIGNAL_AWAITS_NEXT_SESSION",
                                      "signal_key": exit_key})
        if trigger_index is not None and trigger_index + 1 < len(sessions):
            trigger_day = sessions[trigger_index]
            trigger_quote = day_rows[trigger_day.isoformat()]
            fill_day = sessions[trigger_index + 1]
            fill_quote = day_rows[fill_day.isoformat()]
            trigger_at = _instant(trigger_quote["ingested_at"])
            execution_at = cycle_at
            exit_signal = dict(signal, signal_market_date=trigger_day.isoformat(),
                               signal_at=trigger_at.isoformat())
            try:
                evidence = _market_evidence(
                    exit_signal, fill_quote, execution_at=execution_at,
                    fx_reader=fx_reader, signal_at=trigger_at.isoformat(),
                    signal_market_date=trigger_day.isoformat())
                fill = ledger.apply_fill(
                    account_id=account_id, instrument_id=instrument, side="SELL",
                    quantity=quantity, price=fill_quote["close"], currency=currency,
                    idempotency_key=(f"{account_id}:SELL:{instrument}:{exit_reason}:"
                                     f"{trigger_day.isoformat()}"),
                    signal_at=trigger_at.isoformat(), executed_at=execution_at.isoformat(),
                    stop_price=None, evidence=evidence, exit_reason=exit_reason)
            except (ValueError, KeyError, TypeError) as exc:
                blocked = True
                result["rejected"].append({"instrument_id": str(instrument),
                                           "reason": "PAPER_EXIT_EVIDENCE_INVALID:" + str(exc)})
                continue
            result["fills"].append({"instrument_id": str(instrument), "side": "SELL",
                                   "quantity": str(quantity), "exit_reason": exit_reason,
                                   "execution_date": fill_quote["date"], "fill": fill,
                                   "warning": PAPER_WARNING})
            continue
        if trigger_index is not None:
            result["pending"].append({"instrument_id": str(instrument),
                                      "reason": "EXIT_SIGNAL_AWAITS_NEXT_SESSION"})
        latest_day = sessions[-1]
        latest_quote = day_rows[latest_day.isoformat()]
        valuation_at = cycle_at
        try:
            evidence = _market_evidence(signal, latest_quote,
                                        execution_at=valuation_at, fx_reader=fx_reader)
        except (ValueError, KeyError, TypeError) as exc:
            blocked = True
            result["rejected"].append({"instrument_id": str(instrument),
                                       "reason": "PAPER_MARK_EVIDENCE_INVALID:" + str(exc)})
            continue
        marks.append({"instrument_id": str(instrument), "currency": currency,
                      "price": latest_quote["close"],
                      "eur_per_unit": evidence["eur_per_unit"], "evidence": evidence})
    return blocked
