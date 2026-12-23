"""Read-only projection of paired SEC coverage reports. No raw filings leave this module."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

RATIOS = ("operating_margin", "net_margin", "fcf_margin", "roe", "roic",
          "revenue_growth", "cash_conversion")
REASONS = {
    "FCF_MISSING", "FCF_UNRESOLVED", "FCF_STALE", "FCF_PROVENANCE",
    "SHARES_MISSING", "SHARES_UNRESOLVED", "SHARES_STALE", "SHARES_PROVENANCE",
    "DEBT_MISSING", "DEBT_UNRESOLVED", "DEBT_STALE", "DEBT_PROVENANCE",
    "DEBT_AGGREGATE_MISMATCH", "DEBT_UNMODELED_DEBT_COMPONENT",
    "NO_VERIFIED_QUOTE", "IDENTITY_CURRENCY_OR_SPLIT",
    "QUOTE_NOT_OBSERVED", "IDENTITY_NOT_DATED", "SEC_NOT_OBSERVED",
}


def _check(condition):
    if not condition:
        raise ValueError("invalid research evidence")


def _read(path, limit):
    _check(not path.is_symlink() and path.is_file())
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _check(len(raw) <= limit)
    return raw


def _load(directory, digest, policy, session):
    _check(isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest))
    data = _read(directory / (digest + ".json"), 16_000_000)
    _check(sha256(data).hexdigest() == digest)
    report = json.loads(data)
    _check(report["policy"] == policy and report["session"] == session
           and report["schema"] == 1 and report["paper_eligible"] is False
           and report["signal_generated"] is False and 0 < len(report["issuers"]) <= 5000)
    rows = {}
    for row in report["issuers"]:
        cik = row["cik"]
        _check(type(cik) is int and 0 < cik < 10**10 and cik not in rows
               and row["paper_eligible"] is False and isinstance(row["blockers"], list)
               and set(row["blockers"]) <= REASONS)
        symbols = row["symbols"]
        _check(isinstance(symbols, list) and 0 < len(symbols) <= 32
               and all(re.fullmatch(r"[A-Z0-9.-]{1,24}", s) for s in symbols))
        _check(re.fullmatch("[a-f0-9]{64}", row["companyfacts_sha256"]))
        rows[cik] = row
    return rows


# Only these pinned, reviewed statements resolve a face-to-carrying mismatch.
AGGREGATE_REVIEWS = {
    "NDSN": "81262668453e2fe620119733ae3127b4f2dac4e4f9869c6ef62529807d2235f2",
    "PYPL": "95165e2ee4da2d581913cd95e456b733767c04f4cf9b08fa7e50d70362bd3ced",
    "CCL": "d29fd782cbb4e5f2aa60583200f4eb8c551477f13b43120fca88fec8d9075467",
    "ON": "fe45abb0d9d26bac5565eab5f79458884af1392c16aaf234dc9bd9c4459106fa",
}


def _verify_aggregate(row):
    from decimal import Decimal
    from .debt_batch import _reconcile

    symbol, = row["symbols"]
    review = row["debt_review"]
    digest = sha256(json.dumps(review, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    _check(digest == AGGREGATE_REVIEWS.get(symbol)
           and row.get("debt_batch") == {"status": "RECONCILED", "paper_eligible": False})
    evidence = review["evidence"]
    _check(review["source"]["cik"] == row["cik"]
           and evidence["end"] == row["debt"]["period_end"] and evidence["paper_eligible"] is False)
    gross, net, checks = _reconcile(symbol, {k: Decimal(v) for k, v in evidence["gross_evidence"].items()})
    _check(gross == Decimal(evidence["carrying_usd"]) and net == Decimal(evidence["net_debt_usd"])
           and checks == evidence["checks"])


def _status(row, *, allow_aggregate=False):
    scenarios = row["scenarios"]
    if not scenarios:
        _check(row["blockers"])
        return "EXCLUDED"
    _check(set(scenarios) == {"central", "optimistic", "pessimistic"})
    for result in scenarios.values():
        value = result["intrinsic_per_share"]
        _check(type(value) in (float, int) and isfinite(value))
    if "debt_review" in row:
        if allow_aggregate and row["blockers"] == ["DEBT_AGGREGATE_MISMATCH"]:
            _verify_aggregate(row)
        else:
            _check(row["blockers"] in (["DEBT_UNRESOLVED"], ["DEBT_UNMODELED_DEBT_COMPONENT"]))
        return "REVIEWED"
    _check(not row["blockers"])
    return "VALUED"


def _matrix(row, as_of):
    """Only expose coverage, reason codes and dates. Amounts stay in the archive."""
    from .research_matrix import ANNUAL, QUARTER, REASONS as MATRIX_REASONS

    matrix = row["matrix"]
    _check(matrix["paper_eligible"] is False and matrix["signal_generated"] is False)
    public = {}
    for scope, keys in (("annual", ANNUAL), ("quarter", QUARTER)):
        group = matrix[scope]
        status, values = group["status"], group["values"]
        _check(set(status) == set(keys) and set(status.values()) <= MATRIX_REASONS
               and set(values) == {k for k in keys if status[k] == "AVAILABLE"})
        _check(all(type(x) in (float, int) and isfinite(x) for x in values.values()))
        end = group["period_end"]
        if end is not None:
            _check(date.fromisoformat(end) < as_of and date.fromisoformat(end).isoformat() == end)
        if values:
            start = date.fromisoformat(group["period_start"])
            finish = date.fromisoformat(end)
            duration = (finish-start).days
            _check(330 <= duration <= 380 if scope == "annual" else 75 <= duration <= 105)
            _check(finish <= date.fromisoformat(group["filed"]) < as_of
                   and re.fullmatch("[0-9]{10}-[0-9]{2}-[0-9]{6}", group["accession"]))
        public[scope] = dict(period_end=end, status=status)
    return public


def _bounded(row):
    from .valuation import MIN_MARGIN_OF_SAFETY
    from .coverage import SCENARIOS
    evidence = row.get("debt_diagnostic")
    if evidence is None:
        return None
    _check(evidence["paper_eligible"] is False and evidence["signal_generated"] is False
           and evidence["point_valuation"] is False)
    if evidence["status"] == "EXCLUDED":
        _check("sensitivity" not in evidence)
        return None
    _check(evidence["status"] == "BOUNDED_RESEARCH_ONLY" and not row["scenarios"]
           and row["blockers"] == ["DEBT_UNMODELED_DEBT_COMPONENT"]
           and set(evidence["sensitivity"]) == set(SCENARIOS))
    ceiling = {}
    price = row["quote"]["close"]
    _check(type(price) in (int, float) and isfinite(price) and price > 0)
    for scenario, interval in evidence["sensitivity"].items():
        low, high = interval["intrinsic_floor_usd"], interval["intrinsic_ceiling_usd"]
        _check(all(type(x) in (int, float) and isfinite(x) for x in (low, high)) and low <= high)
        below = high * (1-MIN_MARGIN_OF_SAFETY) < price
        _check(interval["below_required_margin_even_at_ceiling"] is below)
        ceiling[scenario] = below
    return ceiling


def diagnostics(report_dir):
    directory = Path(report_dir) / "research-coverage"
    _check(not directory.is_symlink())
    manifest = json.loads(_read(directory / "manifest.json", 2048))
    session = manifest["session"]
    as_of = date.fromisoformat(session)
    _check(as_of.isoformat() == session and as_of <= datetime.now(timezone.utc).date())
    study = _load(directory, manifest["study"], "ACCEPTANCE_ONLY", session)
    strict = _load(directory, manifest["strict"], "LOCAL_RECEIPT_REQUIRED", session)
    _check(study.keys() == strict.keys())
    has_matrix = any("matrix" in row for row in study.values())
    output = []
    for cik, row in study.items():
        local = strict[cik]
        _check(all(row[k] == local[k] for k in ("symbols", "companyfacts_sha256", "observed")))
        received = datetime.fromisoformat(row["observed"])
        _check(received.utcoffset() is not None and received <= datetime.now(timezone.utc))
        status = _status(row, allow_aggregate=True)
        local_status = _status(local)
        if local_status != "EXCLUDED":
            _check(received.astimezone(timezone.utc).date() < as_of
                   and status == local_status and row["scenarios"] == local["scenarios"])
            quote = local["quote"]
            closing = datetime.fromisoformat(quote["close_time"])
            seen = datetime.fromisoformat(quote["observed"])
            _check(closing.utcoffset() is not None and seen.utcoffset() is not None
                   and closing.astimezone(timezone.utc).date() == as_of
                   and seen.astimezone(timezone.utc).date() == as_of and closing <= seen
                   and quote == row["quote"] and quote["date"] == session)
        latest = row.get("latest") or {}
        for value in (latest.get(key) for key in RATIOS):
            _check(value is None or (type(value) in (float, int) and isfinite(value)))
        missing = [key for key in RATIOS if latest.get(key) is None]
        matrix = _matrix(row, as_of) if has_matrix else None
        if matrix:
            missing = [k for k in RATIOS if matrix["annual"]["status"][k] != "AVAILABLE"]
        if row.get("quality") is None:
            missing.append("fcf_resilience")
        output.append(dict(cik=cik, symbols=row["symbols"], status=status, missing=missing,
                           matrix=matrix, debt_ceiling_below_margin=_bounded(row),
                           blockers=row["blockers"], receipt_blockers=local["blockers"],
                           receipt_status=local_status, observed=received.astimezone(timezone.utc).isoformat()))
    output.sort(key=lambda row: row["symbols"][0])
    counts = None
    if has_matrix:
        counts = {scope: {key: sum(item["matrix"][scope]["status"][key] == "AVAILABLE"
                                   for item in output) for key in output[0]["matrix"][scope]["status"]}
                  for scope in ("annual", "quarter")}
    backtest = None
    if "windows" in manifest:
        from .research_windows import research_windows
        digest = manifest["windows"]
        _check(re.fullmatch("[a-f0-9]{64}", digest))
        raw = _read(directory / (digest + ".json"), 2_000_000)
        _check(sha256(raw).hexdigest() == digest)
        backtest = research_windows(json.loads(raw), as_of,
                                    sum(x["status"] != "EXCLUDED" for x in output))
    return dict(session=session, status="ARCHIVED_RESEARCH", paper_eligible=False,
                backtest=backtest,
                indicator_counts=counts,
                sensitivity_count=sum(item["debt_ceiling_below_margin"] is not None for item in output),
                signal_generated=False, issuer_count=len(output),
                standard_count=sum(x["status"] == "VALUED" for x in output),
                reviewed_count=sum(x["status"] == "REVIEWED" for x in output),
                receipt_count=sum(x["receipt_status"] != "EXCLUDED" for x in output),
                issuers=output)
