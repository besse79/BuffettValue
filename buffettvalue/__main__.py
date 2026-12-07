"""Local research-only DCF CLI. No trades, no network, no credentials."""
import argparse
import json
import sys
from pathlib import Path
from .valuation import dcf, sensitivity

REQUIRED = {"free_cash_flow", "growth", "discount", "terminal_growth", "years", "net_debt", "shares", "price"}

def evaluate(payload):
    if not isinstance(payload, dict) or set(payload) - {"sensitivity"} != REQUIRED:
        raise ValueError("DCF JSON must contain exactly: " + ", ".join(sorted(REQUIRED)))
    if any(type(payload[k]) not in (int, float) for k in REQUIRED):
        raise ValueError("all DCF fields must be numeric")
    if type(payload["years"]) is not int:
        raise ValueError("years must be an integer")
    assumptions = {key: payload[key] for key in REQUIRED}
    result = dcf(**assumptions)
    if "sensitivity" in payload:
        grid = payload["sensitivity"]
        if not isinstance(grid, dict) or set(grid) != {"growth_rates", "discount_rates"}:
            raise ValueError("sensitivity requires growth_rates and discount_rates")
        result["sensitivity"] = sensitivity(**assumptions, **grid)
    return {"mode": "RESEARCH_ONLY", "assumptions": assumptions, **result}

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="BuffettValue SEC + MKD sourced DCF only; manual JSON cannot produce valuations"
    )
    parser.add_argument("--input", required=True, type=Path, help="Legacy manual assumptions file (rejected)")
    parser.add_argument("--mkd-instrument", help="Legacy option; manual fundamentals are not accepted")
    parser.add_argument("--currency", choices=["EUR", "USD"])
    parser.parse_args(argv)
    print(
        "DCF_ERROR: offline/manual valuation is disabled; results require SEC Company Facts and MKD price provenance",
        file=sys.stderr,
    )
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
