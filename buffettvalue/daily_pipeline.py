"""Fail-closed daily Buffett research refresh; no account or order writes."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from hashlib import sha256
import json
import os

from .fundamentals import fundamental_quality
from .mkd_observations import observed_history
from .market_calendar import expected_sessions, identity_contains
from .sec import net_debt as sec_net_debt, summarize as sec_summary
from .sec_download import fetch_companyfacts, validate_user_agent
from .valuation import evaluate_dcf_scenarios

MAX_DCF_FCF_AGE_DAYS = 550
MAX_DCF_SHARES_AGE_DAYS = 550


def _identity_bound_date(value):
    """Normalize an MKD date or timezone-aware validity timestamp to its date."""
    if not isinstance(value, str) or not value:
        raise ValueError("identity validity bound is required")
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid identity validity bound") from exc
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("identity validity timestamp must have a timezone")
        return instant.date()


def _daily_dcf_evaluation(document, *, quality, cutoff, signal_at, price_day,
                          price, currency, scenario_policy, market_evidence):
    """Evaluate research DCF only from same-cutoff, accession-bound SEC facts."""
    blocked = {"status": "EXCLUDED", "paper_eligible": False,
               "live_execution_authorized": False}
    if not isinstance(scenario_policy, dict):
        return dict(blocked, reason="DCF_SCENARIO_POLICY_NOT_CONFIGURED")
    policy_id = scenario_policy.get("policy_id")
    scenarios = scenario_policy.get("scenarios")
    if not isinstance(policy_id, str) or not policy_id.strip():
        return dict(blocked, reason="DCF_SCENARIO_POLICY_ID_REQUIRED")
    if not isinstance(scenarios, list) or not scenarios:
        return dict(blocked, reason="DCF_SCENARIOS_REQUIRED")
    max_net_debt_age_days = scenario_policy.get("max_net_debt_age_days")
    if type(max_net_debt_age_days) is not int or max_net_debt_age_days < 0:
        return dict(blocked, reason="DCF_MAX_NET_DEBT_AGE_DAYS_REQUIRED")
    if currency != "USD":
        return dict(blocked, reason="DCF_SEC_USD_MARKET_CURRENCY_MISMATCH")

    facts = sec_summary(document, cutoff)
    annual_fcf = facts.get("annual_fcf") or []
    if facts.get("latest_fcf_status") != "AVAILABLE" or not annual_fcf:
        reason = ("DCF_FCF_MISSING" if facts.get("latest_fcf_status") == "MISSING"
                  else "DCF_FCF_UNRESOLVED")
        return dict(blocked, reason=reason)
    latest_fcf = annual_fcf[-1]
    if (latest_fcf.get("provenance_complete") is not True
            or latest_fcf.get("accession") is None
            or latest_fcf.get("operating_filed") != latest_fcf.get("capex_filed")):
        return dict(blocked, reason="DCF_FCF_FILING_PROVENANCE_INCOMPLETE")
    try:
        fcf_end = date.fromisoformat(latest_fcf["period_end"])
        fcf_age = (price_day - fcf_end).days
    except (KeyError, TypeError, ValueError):
        return dict(blocked, reason="DCF_FCF_PERIOD_INVALID")
    if fcf_age < 0 or fcf_age > MAX_DCF_FCF_AGE_DAYS:
        return dict(blocked, reason="DCF_FCF_STALE")

    shares = facts.get("shares")
    if facts.get("shares_status") == "MISSING":
        return dict(blocked, reason="DCF_SHARES_MISSING")
    if facts.get("shares_status") != "AVAILABLE" or shares is None:
        return dict(blocked, reason="DCF_SHARES_UNRESOLVED")
    share_accessions = shares.get("accessions")
    if (shares.get("provenance_complete") is not True
            or not isinstance(share_accessions, list) or len(share_accessions) != 1):
        return dict(blocked, reason="DCF_SHARES_FILING_PROVENANCE_AMBIGUOUS")
    try:
        shares_end = date.fromisoformat(shares["end"])
        shares_age = (price_day - shares_end).days
    except (KeyError, TypeError, ValueError):
        return dict(blocked, reason="DCF_SHARES_PERIOD_INVALID")
    if shares_age < 0 or shares_age > MAX_DCF_SHARES_AGE_DAYS:
        return dict(blocked, reason="DCF_SHARES_STALE")

    debt = sec_net_debt(document, cutoff)
    if debt.get("status") == "MISSING":
        return dict(blocked, reason="DCF_NET_DEBT_MISSING")
    if debt.get("status") != "AVAILABLE":
        return dict(blocked, reason="DCF_NET_DEBT_UNRESOLVED",
                    debt_reason=debt.get("reason"), debt_component=debt.get("component"))
    try:
        debt_end = date.fromisoformat(debt["period_end"])
        debt_age = (price_day - debt_end).days
    except (KeyError, TypeError, ValueError):
        return dict(blocked, reason="DCF_NET_DEBT_PERIOD_INVALID")
    if debt_age < 0 or debt_age > max_net_debt_age_days:
        return dict(blocked, reason="DCF_NET_DEBT_STALE")

    filed_inputs = {
        "free_cash_flow": {
            "value": latest_fcf["free_cash_flow_usd"],
            "filed_at": latest_fcf["operating_filed"],
            "period_end": latest_fcf["period_end"],
            "accession": latest_fcf["accession"],
            "components": {
                "period_start": latest_fcf["period_start"],
                "operating_cash_flow_usd": latest_fcf["operating_cash_flow_usd"],
                "capex_usd": latest_fcf["capex_usd"],
            },
        },
        "shares": {
            "value": shares["value"], "filed_at": shares["filed"],
            "period_end": shares["end"], "accession": share_accessions[0],
        },
        "net_debt": {
            "value": debt["value_usd"], "filed_at": debt["filed"],
            "period_end": debt["period_end"], "accession": debt["accession"],
            "components": {
                "components_usd": debt["components_usd"],
                "included_additional_debt_usd": debt["included_additional_debt_usd"],
                "not_reported_additional_debt_tags": debt[
                    "not_reported_additional_debt_tags"],
                "reconciled_debt_aggregates_usd": debt[
                    "reconciled_debt_aggregates_usd"],
                "reported_zero_unmodeled_components": debt[
                    "reported_zero_unmodeled_components"],
            },
        },
    }
    try:
        result = evaluate_dcf_scenarios(
            filed_inputs=filed_inputs, price=price,
            quality_score=quality.get("score"),
            quality_max_score=quality.get("max_score"), sec_cutoff=cutoff,
            signal_at=signal_at, scenarios=scenarios,
        )
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        return dict(blocked, reason="DCF_SCENARIO_INPUT_INVALID", detail=str(exc))
    result["policy_id"] = policy_id
    result["sec_cutoff"] = cutoff
    result["fundamental_age_days"] = {
        "free_cash_flow": fcf_age, "shares": shares_age, "net_debt": debt_age,
    }
    result["freshness_limits_days"] = {
        "free_cash_flow": MAX_DCF_FCF_AGE_DAYS,
        "shares": MAX_DCF_SHARES_AGE_DAYS,
        "net_debt": max_net_debt_age_days,
    }
    result["source_currency"] = "USD"
    result["market_price_evidence"] = market_evidence
    result["stop_loss_fraction"] = scenario_policy.get("stop_loss_fraction")
    return result


def _candidate_signal(*, item, dcf_result, quote, signal_at):
    """Create a deterministic, research-labelled BUY candidate after DCF gates."""
    if dcf_result.get("status") != "RESEARCH_GATES_PASSED":
        return None
    scenarios = dcf_result.get("scenarios", [])
    intrinsic = min((row.get("intrinsic_per_share") for row in scenarios), default=None)
    if not isinstance(intrinsic, (int, float)) or intrinsic <= 0:
        return None
    price = quote["close"]
    margin = (intrinsic - price) / intrinsic
    policy_id = dcf_result.get("policy_id")
    identity = f"{item['instrument_id']}|{quote['date']}|{policy_id}|DCF_BUY"
    key = sha256(identity.encode("utf-8")).hexdigest()
    filed_at = max(fact["filed_at"] for fact in dcf_result["filed_inputs"].values())
    warning = "staged_unverified — simulation PAPER uniquement, non certifiée."
    return {
        "signal_key": key, "side": "BUY", "status": "CANDIDATE",
        "instrument_id": item["instrument_id"], "symbol": item.get("symbol"),
        "mic": item.get("mic"), "currency": item.get("currency"),
        "identity_valid_from": item.get("valid_from"),
        "identity_valid_to": item.get("valid_to"),
        "signal_at": signal_at, "signal_market_date": quote["date"],
        "sec_cutoff": dcf_result.get("sec_cutoff"),
        "reference_price": price, "source": "MKD_OBSERVED",
        "provider": dcf_result.get("market_price_evidence", {}).get("provider"),
        "quality_score": dcf_result["quality_score"],
        "quality_max_score": dcf_result["quality_max_score"],
        "dcf_intrinsic_value": intrinsic, "margin_of_safety": margin,
        "fundamentals_filed_at": filed_at,
        "filed_inputs": dcf_result["filed_inputs"],
        "scenarios": scenarios, "policy_id": policy_id,
        "stop_loss_fraction": dcf_result.get("stop_loss_fraction"),
        "market_evidence": dcf_result.get("market_price_evidence"),
        "warning": warning, "simulation_only": True,
        "paper_eligible": False, "live_execution_authorized": False,
    }


def run_daily_scan(universe, *, as_of, sec_user_agent, cache_dir,
                   sec_fetcher=fetch_companyfacts, market_reader=observed_history,
                   dcf_scenario_policy=None):
    """Refresh mapped issuers, rank SEC quality, and optionally evaluate DCF scenarios.

    A DCF scenario policy is caller-provided, with no default assumptions. Its
    output is descriptive research; PAPER remains disabled and no ledger opens.
    """
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware timestamp")
    now = as_of.astimezone(timezone.utc)
    try:
        user_agent = validate_user_agent(sec_user_agent)
    except ValueError:
        user_agent = None
    if not isinstance(universe, list):
        raise ValueError("universe must be an explicitly configured list")
    rows = []
    candidate_signals = []
    seen_ciks, seen_ids = set(), set()
    for item in universe if isinstance(universe, list) else []:
        ticker = item.get("ticker") if isinstance(item, dict) else None
        row = {"ticker": ticker, "status": "EXCLUDED", "paper_eligible": False}
        if not isinstance(item, dict):
            row["reason"] = "INVALID_UNIVERSE_ENTRY"
            rows.append(row)
            continue
        try:
            cik = item.get("cik")
            instrument_id = str(item.get("instrument_id", ""))
            currency = item.get("currency")
            symbol = item.get("symbol")
            mic = item.get("mic")
            if type(cik) is not int or cik < 1:
                raise ValueError("CIK_REQUIRED")
            from uuid import UUID
            instrument_id = str(UUID(instrument_id))
            if not isinstance(item.get("valid_from"), str) or not item["valid_from"]:
                raise ValueError("MKD_IDENTITY_VALID_FROM_REQUIRED")
            valid_from = _identity_bound_date(item["valid_from"])
            valid_to = _identity_bound_date(item["valid_to"]) if item.get("valid_to") else None
            if not isinstance(symbol, str) or not symbol.strip() or not isinstance(mic, str) or len(mic) != 4:
                raise ValueError("MKD_SYMBOL_AND_MIC_REQUIRED")
            if valid_from > now.date() or (valid_to is not None and valid_to <= now.date()):
                raise ValueError("MKD_IDENTITY_NOT_CURRENT_AT_CUTOFF")
            if currency not in ("EUR", "USD"):
                raise ValueError("UNSUPPORTED_CURRENCY")
            if item.get("identity_confirmed") is not True:
                raise ValueError("SEC_MKD_IDENTITY_CONFIRMATION_REQUIRED")
            if cik in seen_ciks or instrument_id in seen_ids:
                raise ValueError("DUPLICATE_ISSUER_OR_MKD_ID")
            seen_ciks.add(cik)
            seen_ids.add(instrument_id)
            if user_agent is None:
                raise ValueError("SEC_CONTACT_NOT_CONFIGURED")
            market_start = now.date() - timedelta(days=14)
            market_end = now.date() - timedelta(days=1)
            market = market_reader(instrument_id, currency=currency, mic=mic.upper(),
                                   start=market_start, end=market_end, as_of=now)
            if not isinstance(market, dict):
                raise ValueError("MKD_RESPONSE_INVALID")
            if (market.get("instrument_id") != instrument_id
                    or market.get("paper_eligible") is not False
                    or market.get("point_in_time_verified") is not False):
                raise ValueError("MKD_RESPONSE_PROVENANCE_INVALID")
            identity = market.get("instrument_identity")
            if (not isinstance(identity, dict) or identity.get("instrument_id") != instrument_id
                    or identity.get("symbol", "").upper() != symbol.upper()
                    or identity.get("mic", "").upper() != mic.upper()
                    or identity.get("currency") != currency
                    or not isinstance(identity.get("provider"), str)
                    or identity.get("provider", "").lower() != "yahoo"):
                raise ValueError("MKD_CURRENT_IDENTITY_MISMATCH")
            if not isinstance(identity.get("valid_from"), str) or not identity["valid_from"]:
                raise ValueError("MKD_IDENTITY_VALID_FROM_REQUIRED")
            identity_from = _identity_bound_date(identity.get("valid_from", ""))
            identity_to = (_identity_bound_date(identity["valid_to"])
                           if identity.get("valid_to") else None)
            if identity_from != valid_from or identity_to != valid_to:
                raise ValueError("MKD_IDENTITY_VALIDITY_MISMATCH")
            if not identity_contains(now.date(), identity_from, identity_to):
                raise ValueError("MKD_IDENTITY_NOT_CURRENT_AT_CUTOFF")
            observations = market.get("items", [])
            if not observations:
                raise ValueError("MKD_OBSERVATION_UNAVAILABLE")
            quote = observations[-1]
            price_day = date.fromisoformat(quote["date"])
            if not identity_contains(price_day, identity_from, identity_to):
                raise ValueError("MKD_BAR_OUTSIDE_IDENTITY_VALIDITY")
            cutoff = price_day - timedelta(days=1)
            required_provenance = ("provider", "revision", "published_at",
                                   "first_available_at", "ingested_at", "observed_at")
            missing_provenance = [key for key in required_provenance if key not in quote]
            if missing_provenance:
                raise ValueError("MKD_PROVENANCE_INCOMPLETE:" + ",".join(missing_provenance))
            if (quote["provider"] != identity["provider"]
                    or type(quote["revision"]) is not int or quote["revision"] < 1):
                raise ValueError("MKD_PROVIDER_OR_REVISION_INVALID")
            if quote.get("quality_status") != "staged_unverified":
                raise ValueError("MKD_QUALITY_NOT_RESEARCH_ELIGIBLE")
            if quote.get("currency") != currency:
                raise ValueError("MKD_CURRENCY_MISMATCH")
            observed = datetime.fromisoformat(quote["observed_at"].replace("Z", "+00:00"))
            first_available = datetime.fromisoformat(quote["first_available_at"].replace("Z", "+00:00"))
            ingested = datetime.fromisoformat(quote["ingested_at"].replace("Z", "+00:00"))
            published = datetime.fromisoformat(quote["published_at"].replace("Z", "+00:00"))
            if (any(value.utcoffset() is None for value in (observed, first_available, ingested, published))
                    or observed != first_available or published > first_available
                    or first_available > ingested or ingested > now or observed > now
                    or observed.date() < price_day):
                raise ValueError("MKD_OBSERVATION_TIME_INVALID")
            coverage_start = max(market_start, identity_from)
            scheduled = expected_sessions(mic.upper(), coverage_start, market_end, as_of=now)
            observation_days = [date.fromisoformat(item["date"]) for item in observations]
            if any(not identity_contains(day, identity_from, identity_to)
                   for day in observation_days):
                raise ValueError("MKD_BAR_OUTSIDE_IDENTITY_VALIDITY")
            present = sorted(set(observation_days))
            if len(present) != len(observations):
                raise ValueError("MKD_REVISION_AMBIGUITY")
            missing = sorted(set(scheduled) - set(present))
            if missing:
                raise ValueError("MKD_EXPECTED_SESSIONS_MISSING:" + ",".join(day.isoformat() for day in missing))
            if not scheduled or price_day != scheduled[-1]:
                raise ValueError("MKD_OBSERVATION_STALE_BY_CALENDAR")
            document, cache_file = sec_fetcher(cik, user_agent, cache_dir)
            if document.get("cik") != cik:
                raise ValueError("SEC_CIK_MISMATCH")
            row["sec_receipt"] = document.get("local_sec_receipt")
            profile = fundamental_quality(document, cutoff)
            resilience = profile.get("fcf_resilience", {})
            score = resilience.get("score") if isinstance(resilience, dict) else None
            if profile.get("status") != "AVAILABLE" or score is None:
                raise ValueError(profile.get("reason") or "SEC_FUNDAMENTALS_UNRESOLVED")
            dcf_result = _daily_dcf_evaluation(
                document, quality=resilience, cutoff=cutoff.isoformat(),
                signal_at=now.isoformat(), price_day=price_day,
                price=quote.get("close"), currency=currency,
                scenario_policy=dcf_scenario_policy,
                market_evidence={
                    **quote,
                    "source": "MKD_OBSERVED", "date": quote["date"],
                    "price": quote["close"], "currency": currency,
                    "instrument_id": instrument_id, "symbol": symbol.upper(),
                    "mic": mic.upper(), "identity_valid_from": valid_from.isoformat(),
                    "identity_valid_to": valid_to.isoformat() if valid_to else None,
                    "published_at": quote["published_at"],
                    "first_available_at": quote["first_available_at"],
                    "observed_at": quote["observed_at"],
                },
            )
            candidate = _candidate_signal(
                item=item, dcf_result=dcf_result, quote=quote,
                signal_at=now.isoformat())
            row.update({
                "status": "RESEARCH_RANKED", "reason": "DESCRIPTIVE_QUALITY_RANK_ONLY",
                "instrument_id": instrument_id, "cik": cik, "currency": currency,
                "symbol": symbol.upper(), "mic": mic.upper(),
                "identity_valid_from": valid_from.isoformat(),
                "identity_valid_to": valid_to.isoformat() if valid_to else None,
                "score": score, "score_basis": "SEC_FCF_RESILIENCE",
                "metrics": profile["latest"], "fundamental_quality": profile,
                "market": {"date": quote["date"], "close": quote["close"],
                           "quality_status": quote["quality_status"],
                           "provider": quote["provider"], "revision": quote["revision"],
                           "first_available_at": quote["first_available_at"],
                           "ingested_at": quote["ingested_at"],
                           "published_at": quote.get("published_at"),
                           "observed_at": quote["observed_at"], "source": "MKD_OBSERVED"},
                "fundamentals_cutoff": cutoff.isoformat(),
                "dcf": dcf_result,
                "candidate_signal": candidate,
                "sec_cache_file": Path(cache_file).name,
                "paper_eligible": False,
            })
            if candidate is not None:
                candidate_signals.append(candidate)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            row["reason"] = str(exc) or "SOURCE_OR_PROVENANCE_UNAVAILABLE"
        rows.append(row)
    ranked = sorted((r for r in rows if r["status"] == "RESEARCH_RANKED"),
                    key=lambda r: (-float(r["score"]), r.get("ticker") or ""))
    excluded = [r for r in rows if r["status"] != "RESEARCH_RANKED"]
    paper_blockers = ["PAPER_CYCLE_DISABLED_BY_DEFAULT",
                      "DAILY_SCANNER_LEDGER_ORCHESTRATION_NOT_ENABLED"]
    if not candidate_signals:
        paper_blockers.append("NO_QUALIFIED_DCF_CANDIDATE_SIGNALS")
    if user_agent is None:
        paper_blockers.append("SEC_CONTACT_NOT_CONFIGURED")
    if not os.getenv("BUFFETTVALUE_PAPER_LEDGER_DSN"):
        paper_blockers.append("BUFFETTVALUE_PAPER_LEDGER_DSN_NOT_CONFIGURED")
    if not ranked:
        paper_blockers.append("NO_CURRENT_RESEARCH_RANKED_CANDIDATES")
    return {
        "as_of": now.isoformat(), "source_policy": "SEC_COMPANYFACTS_PLUS_READ_ONLY_MKD",
        "status": "OK" if ranked else "BLOCKED",
        "reason": None if ranked else "NO_ELIGIBLE_RESEARCH_ROWS",
        "instruments_analyzed": len(rows), "ranked_count": len(ranked),
        "excluded_count": len(excluded), "ranking": ranked, "excluded": excluded,
        "candidate_signals": candidate_signals,
        "persistent_warning": "Données MKD staged_unverified: non certifiées; tout candidat demeure recherche et simulation PAPER uniquement. Aucun ordre, compte ou fill PAPER n'est créé par le scanner. Toute simulation exige identité courante, provenance fournisseur/révision/publication/première disponibilité, séance complète au calendrier, devise EUR/USD, fraîcheur et horodatages non futurs.",
        "paper": {"mode": "RESEARCH_ONLY", "status": "BLOCKED",
                  "paper_enabled": False, "paper_eligible": False,
                  "live_execution_authorized": False, "account_creation": False,
                  "blockers": paper_blockers},
    }


def persist_report(report, output_dir):
    """Keep a timestamped history and atomically update latest.json."""
    import os
    import tempfile

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.fromisoformat(report["as_of"]).astimezone(timezone.utc)
    from uuid import uuid4
    target = directory / f"daily-{timestamp.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid4().hex[:8]}.json"
    encoded = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    for path in (target, directory / "latest.json"):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                             prefix=".daily-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return target


def runtime_diagnostics(*, sec_user_agent, universe_path, report_dir, ledger):
    """Return read-only service diagnostics without fetching data or creating accounts."""
    from .paper_portfolio import read_status_from_dsn
    from datetime import date

    blockers = []
    try:
        validate_user_agent(sec_user_agent)
        sec_contact_configured = True
    except ValueError:
        sec_contact_configured = False
        blockers.append("SEC_CONTACT_NOT_CONFIGURED")

    universe_configured = bool(universe_path)
    dated_entries = 0
    if not universe_configured:
        blockers.append("BUFFETTVALUE_UNIVERSE_NOT_CONFIGURED")
    else:
        try:
            with open(universe_path, encoding="utf-8") as handle:
                universe = json.load(handle)
            if not isinstance(universe, list) or not universe:
                raise ValueError("universe must be a non-empty list")
            for item in universe:
                if not isinstance(item, dict):
                    raise ValueError("invalid universe row")
                required = ("ticker", "cik", "instrument_id", "currency", "symbol", "mic",
                            "valid_from", "identity_confirmed")
                if any(key not in item for key in required):
                    raise ValueError("universe row is incomplete")
                if not isinstance(item["valid_from"], str) or not item["valid_from"]:
                    raise ValueError("identity valid_from is required")
                valid_from = _identity_bound_date(item["valid_from"])
                if type(item["cik"]) is not int or item["cik"] <= 0:
                    raise ValueError("positive CIK is required")
                from uuid import UUID
                UUID(str(item["instrument_id"]))
                if item["currency"] not in ("EUR", "USD") or item["identity_confirmed"] is not True:
                    raise ValueError("currency and confirmed identity are required")
                if item.get("valid_to"):
                    valid_to = _identity_bound_date(item["valid_to"])
                    if valid_to <= valid_from:
                        raise ValueError("identity interval must be non-empty")
                dated_entries += 1
        except (OSError, ValueError, TypeError):
            blockers.append("BUFFETTVALUE_UNIVERSE_INVALID_OR_UNDATED")
            dated_entries = 0

    ledger_status = read_status_from_dsn(ledger, "buffettvalue-paper-500-eur")
    if ledger_status.get("status") != "AVAILABLE":
        blockers.append("BUFFETTVALUE_PAPER_LEDGER_UNAVAILABLE")

    report = None
    if report_dir:
        try:
            with open(Path(report_dir) / "latest.json", encoding="utf-8") as handle:
                latest = json.load(handle)
            if isinstance(latest, dict):
                report = {key: latest.get(key) for key in
                          ("as_of", "status", "instruments_analyzed", "ranked_count", "excluded_count")}
        except (OSError, ValueError, TypeError):
            pass
    if report is None:
        blockers.append("DAILY_SCAN_REPORT_NOT_AVAILABLE")
    elif report.get("status") != "OK":
        blockers.append("LATEST_DAILY_SCAN_BLOCKED")

    return {
        "status": "DIAGNOSTICS_AVAILABLE" if not blockers else "BLOCKED",
        "mode": "RESEARCH_ONLY", "paper_enabled": False, "paper_eligible": False,
        "live_execution_authorized": False, "account_creation": False,
        "sec_contact_configured": sec_contact_configured,
        "dated_universe_configured": universe_configured and dated_entries > 0,
        "dated_universe_entries": dated_entries,
        "ledger_status": ledger_status.get("status"),
        "latest_daily_scan": report,
        "blockers": blockers,
        "persistent_warning": "MKD staged_unverified reste non certifié; cette route ne déclenche aucun scan ni transaction.",
    }


def main(argv=None):
    import argparse
    import os
    from . import sec_download

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe", default=os.getenv("BUFFETTVALUE_UNIVERSE"))
    parser.add_argument("--cache-dir", default=os.getenv("SEC_CACHE_DIR", str(Path.home()/".cache/buffettvalue/sec")))
    parser.add_argument("--output", default="-")
    parser.add_argument("--output-dir", default=os.getenv("BUFFETTVALUE_REPORT_DIR"))
    parser.add_argument("--dcf-scenario-policy", default=None,
                        help="explicit JSON policy with scenario assumptions; no defaults are applied")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    if not args.universe:
        result = {"status": "BLOCKED", "as_of": now.isoformat(),
                  "reason": "BUFFETTVALUE_UNIVERSE_NOT_CONFIGURED",
                  "paper": {"mode": "RESEARCH_ONLY", "paper_enabled": False,
                            "paper_eligible": False, "account_creation": False}}
    else:
        try:
            with open(args.universe, encoding="utf-8") as handle:
                universe = json.load(handle)
        except (OSError, ValueError, TypeError) as exc:
            result = {"status": "BLOCKED", "as_of": now.isoformat(),
                      "reason": "UNIVERSE_CONFIGURATION_INVALID",
                      "detail": type(exc).__name__,
                      "paper": {"mode": "RESEARCH_ONLY", "paper_enabled": False,
                                "paper_eligible": False, "account_creation": False}}
        else:
            scenario_policy = None
            policy_error = None
            if args.dcf_scenario_policy:
                try:
                    with open(args.dcf_scenario_policy, encoding="utf-8") as handle:
                        scenario_policy = json.load(handle)
                    if not isinstance(scenario_policy, dict):
                        policy_error = "DCF_SCENARIO_POLICY_MUST_BE_AN_OBJECT"
                except (OSError, ValueError, TypeError):
                    policy_error = "DCF_SCENARIO_POLICY_INVALID_OR_UNREADABLE"
            if policy_error:
                result = {"status": "BLOCKED", "as_of": now.isoformat(),
                          "reason": policy_error,
                          "paper": {"mode": "RESEARCH_ONLY", "paper_enabled": False,
                                    "paper_eligible": False, "account_creation": False}}
            else:
                try:
                    result = run_daily_scan(
                        universe, as_of=now,
                        sec_user_agent=os.getenv("SEC_USER_AGENT"),
                        cache_dir=args.cache_dir,
                        dcf_scenario_policy=scenario_policy)
                except (OSError, ValueError, TypeError) as exc:
                    result = {"status": "BLOCKED", "as_of": now.isoformat(),
                              "reason": "DAILY_SCAN_CONFIGURATION_INVALID",
                              "detail": type(exc).__name__,
                              "paper": {"mode": "RESEARCH_ONLY", "paper_enabled": False,
                                        "paper_eligible": False, "account_creation": False}}
    output = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.output_dir:
        persist_report(result, args.output_dir)
    if args.output == "-":
        print(output, end="")
    else:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as handle:
            handle.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
