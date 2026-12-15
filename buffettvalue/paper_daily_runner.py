"""Daily SEC/MKD research plus explicitly gated isolated PAPER orchestration.

The runner is disabled unless PAPER_SIMULATION_ONLY is exactly ``true``. It has
no broker integration and always retains the staged_unverified warning.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from math import isfinite

from .daily_pipeline import persist_report, run_daily_scan
from .paper_cycle import (PAPER_ACCOUNT_ID, PAPER_WARNING, run_daily_paper_cycle,
                          ScenarioEvidenceError, validate_risk_policy)
from .sec_download import validate_user_agent


def _validate_universe(universe):
    from datetime import date
    from uuid import UUID

    if not isinstance(universe, list) or not universe:
        raise ValueError("universe must be a non-empty list")
    required = ("ticker", "cik", "instrument_id", "currency", "symbol", "mic",
                "valid_from", "identity_confirmed")
    seen_ids, seen_ciks = set(), set()
    for item in universe:
        if not isinstance(item, dict) or any(key not in item for key in required):
            raise ValueError("universe row is incomplete")
        if (type(item["cik"]) is not int or item["cik"] <= 0
                or item["currency"] not in ("EUR", "USD")
                or item["identity_confirmed"] is not True
                or not isinstance(item["ticker"], str) or not item["ticker"].strip()
                or not isinstance(item["symbol"], str) or not item["symbol"].strip()
                or not isinstance(item["mic"], str) or len(item["mic"]) != 4):
            raise ValueError("universe row identity is invalid")
        UUID(str(item["instrument_id"]))
        start = date.fromisoformat(item["valid_from"])
        end = date.fromisoformat(item["valid_to"]) if item.get("valid_to") else None
        if end is not None and end <= start:
            raise ValueError("universe identity dates are invalid")
        if item["instrument_id"] in seen_ids or item["cik"] in seen_ciks:
            raise ValueError("duplicate identity mapping")
        seen_ids.add(item["instrument_id"])
        seen_ciks.add(item["cik"])
    return universe


def _scenario_policy_errors(policy):
    errors = []
    if not isinstance(policy, dict):
        return ["DCF_SCENARIO_POLICY_NOT_CONFIGURED"]
    expected_policy_keys = {"policy_id", "max_net_debt_age_days", "scenarios",
                            "stop_loss_fraction"}
    if set(policy) != expected_policy_keys:
        errors.append("DCF_SCENARIO_POLICY_FIELDS_INVALID")
    if not isinstance(policy.get("policy_id"), str) or not policy["policy_id"].strip():
        errors.append("DCF_SCENARIO_POLICY_ID_REQUIRED")
    if type(policy.get("max_net_debt_age_days")) is not int or policy["max_net_debt_age_days"] < 0:
        errors.append("DCF_MAX_NET_DEBT_AGE_DAYS_REQUIRED")
    scenarios = policy.get("scenarios")
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 10:
        errors.append("DCF_SCENARIOS_REQUIRED")
    else:
        names = set()
        for scenario in scenarios:
            if not isinstance(scenario, dict):
                errors.append("DCF_SCENARIO_INVALID")
                continue
            if set(scenario) != {"name", "growth", "discount", "terminal_growth", "years"}:
                errors.append("DCF_SCENARIO_FIELDS_INVALID")
            name = scenario.get("name")
            if not isinstance(name, str) or not name.strip() or name in names:
                errors.append("DCF_SCENARIO_NAME_INVALID_OR_DUPLICATE")
            else:
                names.add(name)
            required = ("growth", "discount", "terminal_growth", "years")
            if any(key not in scenario for key in required):
                errors.append("DCF_SCENARIO_ASSUMPTIONS_INCOMPLETE")
                continue
            numeric = (scenario["growth"], scenario["discount"], scenario["terminal_growth"])
            if (any(isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value) for value in numeric)
                    or type(scenario["years"]) is not int or scenario["years"] < 1
                    or scenario["discount"] <= scenario["terminal_growth"]):
                errors.append("DCF_SCENARIO_ASSUMPTIONS_INVALID")
    stop = policy.get("stop_loss_fraction")
    try:
        if isinstance(stop, bool) or not 0 < float(stop) < 1:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        errors.append("PAPER_STOP_POLICY_REQUIRED")
    return errors


def _load_json(path, missing_reason, invalid_reason):
    if not path:
        return None, [missing_reason]
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle), []
    except (OSError, ValueError, TypeError):
        return None, [invalid_reason]


def _dsn_target(dsn):
    if not isinstance(dsn, str) or not dsn.strip():
        return None
    try:
        from psycopg.conninfo import conninfo_to_dict
        values = conninfo_to_dict(dsn)
    except (ImportError, ValueError, TypeError):
        return None
    host = (values.get("host") or "").lower()
    port = values.get("port") or "5432"
    database = (values.get("dbname") or "").lower()
    if not database:
        return None
    return host, str(port), database


def paper_runner_status(*, paper_simulation_only, ledger_dsn, scenario_policy,
                        risk_policy, sec_user_agent, universe_path,
                        generic_ledger_dsns=(), universe=None):
    """Return precise readiness blockers without connecting or writing anywhere."""
    blockers = []
    if paper_simulation_only is not True:
        blockers.append("PAPER_SIMULATION_ONLY_NOT_EXPLICIT_TRUE")
    try:
        validate_user_agent(sec_user_agent)
    except ValueError:
        blockers.append("SEC_CONTACT_NOT_CONFIGURED")
    if universe is not None:
        try:
            _validate_universe(universe)
        except (ValueError, TypeError):
            blockers.append("BUFFETTVALUE_UNIVERSE_INVALID_OR_EMPTY")
    elif not universe_path:
        blockers.append("BUFFETTVALUE_UNIVERSE_NOT_CONFIGURED")
    else:
        try:
            with open(universe_path, encoding="utf-8") as handle:
                universe = json.load(handle)
            _validate_universe(universe)
        except (OSError, ValueError, TypeError):
            blockers.append("BUFFETTVALUE_UNIVERSE_INVALID_OR_EMPTY")
    blockers.extend(_scenario_policy_errors(scenario_policy))
    if risk_policy is None:
        validated_risk = None
        blockers.append("PAPER_RISK_POLICY_NOT_CONFIGURED")
    else:
        try:
            validated_risk = validate_risk_policy(risk_policy)
        except (ValueError, TypeError, ArithmeticError):
            validated_risk = None
            blockers.append("PAPER_RISK_POLICY_INVALID")
    if validated_risk is not None and isinstance(scenario_policy, dict):
        try:
            if float(scenario_policy["stop_loss_fraction"]) != float(validated_risk["stop_loss_fraction"]):
                blockers.append("PAPER_STOP_POLICY_MISMATCH")
        except (KeyError, TypeError, ValueError, OverflowError):
            blockers.append("PAPER_STOP_POLICY_MISMATCH")
    if not isinstance(ledger_dsn, str) or not ledger_dsn.strip():
        blockers.append("BUFFETTVALUE_PAPER_LEDGER_DSN_NOT_CONFIGURED")
    else:
        target = _dsn_target(ledger_dsn)
        if target is None:
            blockers.append("BUFFETTVALUE_PAPER_LEDGER_DSN_INVALID_OR_UNVERIFIABLE")
        for generic_dsn in (item for item in generic_ledger_dsns if item):
            generic_target = _dsn_target(generic_dsn)
            if target is None or generic_target is None:
                blockers.append("PAPER_LEDGER_DSN_ISOLATION_CANNOT_BE_VERIFIED")
            elif target == generic_target:
                blockers.append("PAPER_LEDGER_DSN_MUST_BE_SEPARATE_FROM_RESEARCH_OR_SHARED_LEDGER")
    return {"status": "READY" if not blockers else "BLOCKED",
            "mode": "PAPER_SIMULATION_ONLY" if not blockers else "RESEARCH_ONLY",
            "paper_enabled": False, "paper_eligible": False,
            "live_execution_authorized": False, "account_creation": False,
            "blockers": blockers, "persistent_warning": PAPER_WARNING}


def _read_policy_env(path_env, missing_reason, invalid_reason):
    return _load_json(os.getenv(path_env), missing_reason, invalid_reason)


def run_daily_paper_pipeline(*, universe, as_of, sec_user_agent, cache_dir,
                             paper_simulation_only, ledger_dsn, scenario_policy,
                             risk_policy, account_id=PAPER_ACCOUNT_ID,
                             generic_ledger_dsns=(),
                             sec_fetcher=None, market_reader=None, fx_reader=None,
                             connect_factory=None, scan_fn=None):
    """Chain research to the isolated ledger only after every explicit gate passes."""
    from .daily_pipeline import fetch_companyfacts, observed_history
    from .fx import observed_rate

    sec_fetcher = sec_fetcher or fetch_companyfacts
    market_reader = market_reader or observed_history
    fx_reader = fx_reader or observed_rate
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone aware")
    now = as_of.astimezone(timezone.utc)
    scan_fn = scan_fn or run_daily_scan
    try:
        report = scan_fn(
            universe, as_of=now, sec_user_agent=sec_user_agent, cache_dir=cache_dir,
            sec_fetcher=sec_fetcher, market_reader=market_reader,
            dcf_scenario_policy=scenario_policy)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return {"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                "paper_enabled": False, "paper_eligible": False,
                "live_execution_authorized": False,
                "as_of": now.isoformat(), "candidate_signals": [],
                "reason": "DAILY_RESEARCH_SCAN_FAILED",
                "scan_error_type": type(exc).__name__,
                "persistent_warning": PAPER_WARNING,
                "paper_runner": {"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                                 "paper_enabled": False, "account_creation": False,
                                 "blockers": ["DAILY_RESEARCH_SCAN_FAILED"],
                                 "cycle": None, "persistent_warning": PAPER_WARNING}}
    blocker_status = paper_runner_status(
        paper_simulation_only=paper_simulation_only, ledger_dsn=ledger_dsn,
        scenario_policy=scenario_policy, risk_policy=risk_policy,
        sec_user_agent=sec_user_agent, universe_path=None,
        generic_ledger_dsns=generic_ledger_dsns, universe=universe)
    blockers = list(blocker_status["blockers"])
    has_candidates = bool(report.get("candidate_signals"))
    if not has_candidates:
        blockers.append("NO_QUALIFIED_DCF_CANDIDATE_SIGNALS")
    report["paper_runner"] = {**blocker_status, "blockers": blockers}
    if paper_simulation_only is not True or blocker_status["blockers"]:
        report["paper_runner"].update({"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                                      "paper_enabled": False, "account_creation": False,
                                      "cycle": None})
        return report

    if connect_factory is None:
        try:
            import psycopg
        except ImportError as exc:
            report["paper_runner"].update({"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                                          "blockers": ["PSYCOPG_DRIVER_UNAVAILABLE"],
                                          "paper_enabled": False, "account_creation": False,
                                          "cycle": None})
            return report
        connect_factory = psycopg.connect
    from .paper_portfolio import PostgresPaperLedger
    try:
        with connect_factory(ledger_dsn) as connection:
            cycle = run_daily_paper_cycle(
                report, ledger=PostgresPaperLedger(connection), cycle_at=now,
                market_reader=market_reader, fx_reader=fx_reader,
                paper_simulation_only=True, risk_policy=risk_policy,
                account_id=account_id)
    except Exception as exc:
        failures = ["PAPER_LEDGER_OR_CYCLE_FAILED"]
        if isinstance(exc, ScenarioEvidenceError) and str(exc) in {
                "PAPER_DCF_SCENARIO_FORMAT_INVALID", "PAPER_DCF_SCENARIO_OUTPUT_MISMATCH",
                "PAPER_DCF_SCENARIO_RECALCULATION_FAILED"}:
            failures.append(str(exc))
        report["paper_runner"].update({
            "status": "BLOCKED", "mode": "RESEARCH_ONLY",
            "paper_enabled": False, "account_creation": False,
            "blockers": list(dict.fromkeys(
                report["paper_runner"]["blockers"] + failures)),
            "cycle": None, "failure_type": type(exc).__name__,
        })
        return report
    report["paper_runner"].update({"status": cycle["status"],
                                  "mode": cycle["mode"],
                                  "paper_enabled": True,
                                  "account_creation": True,
                                  "cycle": cycle})
    return report


def paper_runner_environment_status():
    """Expose the exact on-disk/env readiness blockers without a scan or DB call."""
    config = _configuration_from_environment()
    result = paper_runner_status(
        paper_simulation_only=os.getenv("PAPER_SIMULATION_ONLY") == "true",
        ledger_dsn=os.getenv("BUFFETTVALUE_PAPER_LEDGER_DSN"),
        scenario_policy=config["scenario_policy"], risk_policy=config["risk_policy"],
        sec_user_agent=os.getenv("SEC_USER_AGENT"),
        universe_path=config["universe_path"],
        generic_ledger_dsns=(os.getenv("BUFFETTVALUE_PAPER_DSN"),
                             os.getenv("BUFFETT_PAPER_DSN")))
    result["blockers"] = list(dict.fromkeys(
        result["blockers"] + config["config_blockers"]))
    if result["blockers"]:
        result.update({"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                       "paper_enabled": False, "account_creation": False})
    return result


def _configuration_from_environment():
    universe_path = os.getenv("BUFFETTVALUE_UNIVERSE")
    scenario, scenario_errors = _read_policy_env(
        "BUFFETTVALUE_DCF_SCENARIO_POLICY", "DCF_SCENARIO_POLICY_NOT_CONFIGURED",
        "DCF_SCENARIO_POLICY_INVALID_OR_UNREADABLE")
    risk, risk_errors = _read_policy_env(
        "BUFFETTVALUE_PAPER_RISK_POLICY", "PAPER_RISK_POLICY_NOT_CONFIGURED",
        "PAPER_RISK_POLICY_INVALID_OR_UNREADABLE")
    universe = None
    universe_errors = []
    if not universe_path:
        universe_errors.append("BUFFETTVALUE_UNIVERSE_NOT_CONFIGURED")
    else:
        try:
            with open(universe_path, encoding="utf-8") as handle:
                universe = json.load(handle)
            _validate_universe(universe)
        except (OSError, ValueError, TypeError):
            universe_errors.append("BUFFETTVALUE_UNIVERSE_INVALID_OR_EMPTY")
    return {
        "universe_path": universe_path, "universe": universe,
        "scenario_policy": scenario, "risk_policy": risk,
        "config_blockers": scenario_errors + risk_errors + universe_errors,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true", help="read configuration readiness only; no scan or writes")
    parser.add_argument("--output", default="-", help="JSON output path; default stdout")
    args = parser.parse_args(argv)
    config = _configuration_from_environment()
    enabled = os.getenv("PAPER_SIMULATION_ONLY") == "true"
    ledger_dsn = os.getenv("BUFFETTVALUE_PAPER_LEDGER_DSN")
    generic_dsns = (os.getenv("BUFFETTVALUE_PAPER_DSN"), os.getenv("BUFFETT_PAPER_DSN"))
    sec_user_agent = os.getenv("SEC_USER_AGENT")
    common = dict(
        paper_simulation_only=enabled, ledger_dsn=ledger_dsn,
        scenario_policy=config["scenario_policy"], risk_policy=config["risk_policy"],
        sec_user_agent=sec_user_agent, universe_path=config["universe_path"],
        generic_ledger_dsns=generic_dsns)
    if args.status:
        result = paper_runner_status(**common)
        result["blockers"] = list(dict.fromkeys(
            result["blockers"] + config["config_blockers"]))
        result["configuration_blockers"] = config["config_blockers"]
    elif config["universe"] is None:
        result = paper_runner_status(**common)
        result.update({"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                       "paper_enabled": False, "account_creation": False,
                       "blockers": list(dict.fromkeys(
                           result["blockers"] + config["config_blockers"])),
                       "reason": "BUFFETTVALUE_UNIVERSE_CONFIGURATION_REQUIRED"})
    else:
        result = run_daily_paper_pipeline(
            universe=config["universe"], as_of=datetime.now(timezone.utc),
            sec_user_agent=sec_user_agent,
            cache_dir=os.getenv("SEC_CACHE_DIR", str(Path.home()/".cache/buffettvalue/sec")),
            paper_simulation_only=enabled, ledger_dsn=ledger_dsn,
            scenario_policy=config["scenario_policy"], risk_policy=config["risk_policy"],
            generic_ledger_dsns=generic_dsns)
        if config["config_blockers"]:
            result["paper_runner"]["blockers"] = list(dict.fromkeys(
                result["paper_runner"]["blockers"] + config["config_blockers"]))
            result["paper_runner"].update({"status": "BLOCKED", "mode": "RESEARCH_ONLY",
                                          "paper_enabled": False, "account_creation": False})
    output = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    report_dir = os.getenv("BUFFETTVALUE_REPORT_DIR")
    if args.status is False and report_dir and "as_of" in result:
        persist_report(result, report_dir)
    if args.output == "-":
        print(output, end="")
    else:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
