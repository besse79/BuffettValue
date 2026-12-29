"""Run the local, unverified SEC research screen without network access."""
import argparse
import json
import sys
from pathlib import Path

from .research import screen_backtest

_REQUIRED = {"prices", "growth", "discount", "terminal_growth", "years",
             "net_debt_usd", "min_quality", "min_margin"}
_OPTIONAL = {"max_fcf_age_days", "max_shares_age_days",
             "forward_days", "max_forward_delay_days", "benchmark_prices",
             "net_debt_history", "max_net_debt_age_days", "net_debt_source",
             "assumptions_history", "max_assumptions_age_days", "dcf_scenarios",
             "evaluation_start", "evaluation_end", "sec_filing_lag_days", "fcf_basis",
             "cash_distributions", "one_way_cost_bps", "observed_drawdown",
             "annualized_returns", "require_filing_provenance", "share_splits",
             "max_terminal_share", "max_nonpositive_fcf_streak", "min_positive_fcf_years",
             "min_fcf_improvement_years", "max_fcf_decline_streak"}


def evaluate(document, payload):
    """Evaluate explicit USD inputs; never infer missing assumptions."""
    if not isinstance(payload, dict) or not _REQUIRED <= payload.keys() or payload.keys() - (_REQUIRED | _OPTIONAL):
        raise ValueError("research JSON must contain the required fields and only supported optional fields")
    return screen_backtest(document, **payload)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args == ["--private-v13"]:
        from .research_v13 import scan
        try:
            print(json.dumps(scan(json.load(sys.stdin)), allow_nan=False, sort_keys=True))
        except (ValueError, KeyError, TypeError, ArithmeticError, IndexError) as error:
            sys.exit(f"Invalid research panel: {error}")
        return 0
    parser = argparse.ArgumentParser(description="Offline SEC research screen; no orders")
    parser.add_argument("--company-facts", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path, help="JSON prices and research assumptions")
    args = parser.parse_args(argv)
    try:
        document = json.loads(args.company_facts.read_text(encoding="utf-8"))
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        result = evaluate(document, payload)
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, TypeError, OverflowError, ZeroDivisionError, AttributeError, KeyError) as exc:
        print(f"RESEARCH_ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
