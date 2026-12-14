"""V1 read-only research API. No order execution."""
import os
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from uuid import UUID
from typing import Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, FiniteFloat
from .__main__ import evaluate
from .mkd_observations import observed_history
from .fx import to_eur
from . import sec_download
from .sec import summarize, net_debt as sec_net_debt
from .fundamentals import fundamental_quality
from .paper_portfolio import read_status_from_dsn
from .paper_daily_runner import paper_runner_environment_status
from .daily_pipeline import runtime_diagnostics, _identity_bound_date
from .market_calendar import identity_contains
from .coverage import SCENARIOS, sensitivity
from .identity import resolve_identity

app = FastAPI(title="BuffettValue", version="1.0.0")

class Assumptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    free_cash_flow: FiniteFloat
    growth: FiniteFloat
    discount: FiniteFloat
    terminal_growth: FiniteFloat
    years: StrictInt
    net_debt: FiniteFloat
    shares: FiniteFloat
    price: FiniteFloat

class MarketDCF(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: UUID
    currency: Literal["EUR","USD"]
    assumptions: Assumptions

@app.get("/v1/paper/status")
def paper_status():
    """Expose PAPER runner blockers and persisted ledger state read-only."""
    runner = paper_runner_environment_status()
    ledger_dsn = os.getenv("BUFFETTVALUE_PAPER_LEDGER_DSN")
    isolation_blockers = {
        "BUFFETTVALUE_PAPER_LEDGER_DSN_INVALID_OR_UNVERIFIABLE",
        "PAPER_LEDGER_DSN_ISOLATION_CANNOT_BE_VERIFIED",
        "PAPER_LEDGER_DSN_MUST_BE_SEPARATE_FROM_RESEARCH_OR_SHARED_LEDGER",
    }
    if isolation_blockers.intersection(runner.get("blockers", [])):
        ledger = {"status": "BLOCKED", "positions": [], "trade_count": 0,
                  "reason": "PAPER ledger DSN is not isolated or verifiable"}
    else:
        ledger = read_status_from_dsn(ledger_dsn, "buffettvalue-paper-500-eur")
    missing = list(runner.get("blockers", []))
    if ledger.get("status") != "AVAILABLE":
        missing.append(ledger.get("reason", "BUFFETTVALUE_PAPER_LEDGER_UNAVAILABLE"))
    enabled = (runner.get("status") == "READY" and not missing
               and ledger.get("status") == "AVAILABLE"
               and runner.get("live_execution_authorized") is False)
    return {
        "mode": "PAPER_SIMULATION_ONLY" if enabled else "RESEARCH_ONLY",
        "paper_enabled": enabled,
        "endpoint_read_only": True,
        "paper_eligible": False,
        "live_execution_authorized": False,
        "account_creation": False,
        "runner_status": runner.get("status"),
        "runner_blockers": runner.get("blockers", []),
        "ledger_status": ledger.get("status"),
        "initial_capital_eur": ledger.get("initial_cash_eur", "500.00"),
        "cash_eur": ledger.get("cash_eur"),
        "equity_eur": ledger.get("equity_eur"),
        "positions": ledger.get("positions", []),
        "trade_count": ledger.get("trade_count", 0),
        "recent_signals": ledger.get("recent_signals", []),
        "recent_cycles": ledger.get("recent_cycles", []),
        "last_trade_at": ledger.get("last_trade_at"),
        "last_valuation": ledger.get("last_valuation"),
        "ineligibility_reasons": list(dict.fromkeys(missing)),
        "data_notice": "staged_unverified — PAPER simulation only, not certified. Live execution is never authorized.",
    }


@app.get("/v1/research/daily/status")
def daily_research_status():
    """Expose persisted scanner diagnostics without running SEC/MKD requests."""
    return runtime_diagnostics(
        sec_user_agent=os.getenv("SEC_USER_AGENT"),
        universe_path=os.getenv("BUFFETTVALUE_UNIVERSE"),
        report_dir=os.getenv("BUFFETTVALUE_REPORT_DIR",
                             str(Path.home() / ".local/state/buffettvalue/daily-research")),
        ledger=os.getenv("BUFFETTVALUE_PAPER_LEDGER_DSN"),
    )


@app.get("/health")
def health():
    return {"status":"ok","mode":"RESEARCH_ONLY","paper_enabled":False}

@app.post("/v1/dcf")
def calculate(_body: dict):
    raise HTTPException(422, "Un DCF exige des données SEC et un cours MKD avec provenance; les hypothèses seules ne produisent pas de résultat")


@app.post("/v1/dcf/market")
def market(_body: dict):
    raise HTTPException(422, "Un cours MKD seul ne suffit pas: les fondamentaux doivent provenir de SEC")


class SecDCF(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sec_document: dict
    growth: FiniteFloat
    discount: FiniteFloat
    terminal_growth: FiniteFloat
    years: StrictInt
    net_debt: FiniteFloat
    price: FiniteFloat


class AutomatedSecMarketDCF(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cik: StrictInt
    instrument_id: UUID
    currency: Literal["EUR","USD"]
    growth: FiniteFloat
    discount: FiniteFloat
    terminal_growth: FiniteFloat
    years: StrictInt


class IdentityLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: StrictStr


@app.post("/v1/identity/resolve")
def identity_lookup(body: IdentityLookup):
    """Resolve one ticker through SEC's directory and an exact MKD listing."""
    try:
        user_agent = sec_download.validate_user_agent(os.getenv("SEC_USER_AGENT"))
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        return resolve_identity(
            ticker=body.ticker, sec_user_agent=user_agent,
            mkd_base_url=os.getenv("MKD_API_URL", "http://127.0.0.1:8100"),
            as_of=now, ticker_fetcher=sec_download.fetch_ticker_directory,
        )
    except LookupError as exc:
        code = str(exc)
        status = 404 if code == "SEC_TICKER_NOT_FOUND" else 409 if code in (
            "SEC_TICKER_AMBIGUOUS", "SEC_MKD_ISSUER_NAME_MISMATCH") else 422
        raise HTTPException(status, code) from exc
    except OSError as exc:
        raise HTTPException(503, "SEC or MKD identity source unavailable") from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/v1/dcf/sec-market")
def sec_market_dcf(body: AutomatedSecMarketDCF):
    """Fetch SEC Company Facts and a read-only MKD quote for a PIT research DCF."""
    try:
        user_agent = sec_download.validate_user_agent(os.getenv("SEC_USER_AGENT"))
    except ValueError as exc:
        raise HTTPException(
            503,
            f"{exc}; configure ~/.config/buffettvalue/sec.env with your own SEC contact",
        ) from exc
    now = datetime.now(timezone.utc)

    try:
        # Keep the query within MKD's daily observation window and exclude
        # filings made on the quote date because SEC facts contain dates, not
        # intraday publication times.
        market_doc = observed_history(
            str(body.instrument_id), currency=body.currency,
            start=now.date() - timedelta(days=4),
            end=now.date() - timedelta(days=1), as_of=now,
        )
        if not market_doc.get("items"):
            raise HTTPException(404, "No recent MKD observations")
        quote = market_doc["items"][-1]
        price_day = date.fromisoformat(quote["date"])
        observed_at = datetime.fromisoformat(quote["observed_at"].replace("Z", "+00:00"))
        if observed_at.utcoffset() is None or observed_at > now:
            raise ValueError("invalid MKD observation time")
        if not 0 <= (now.date() - price_day).days <= 4:
            raise HTTPException(404, "MKD observation is stale")
        cutoff = min(now.date() - timedelta(days=1), price_day - timedelta(days=1))

        identity = market_doc.get("instrument_identity")
        if not isinstance(identity, dict) or not identity.get("symbol"):
            raise ValueError("MKD instrument identity required")
        start = _identity_bound_date(identity.get("valid_from"))
        end = _identity_bound_date(identity["valid_to"]) if identity.get("valid_to") else None
        if not identity_contains(price_day, start, end) or not identity_contains(now.date(), start, end):
            raise ValueError("MKD quote outside current listing validity")
        confirmed = identity_lookup(IdentityLookup(ticker=identity["symbol"]))
        if (confirmed.get("cik") != body.cik or confirmed.get("instrument_id") != str(body.instrument_id)
                or confirmed.get("currency") != body.currency or quote.get("currency") != body.currency
                or any(not identity.get(k) or confirmed.get(k) != identity[k]
                       for k in ("symbol", "mic", "instrument_id", "currency"))):
            raise HTTPException(409, "SEC and MKD identity mismatch")
        cache_dir = os.getenv(
            "SEC_CACHE_DIR",
            str(Path.home() / ".cache" / "buffettvalue" / "sec"),
        )
        document, cache_file = sec_download.fetch_companyfacts(
            body.cik, user_agent=user_agent, cache_dir=cache_dir,
        )
        if document.get("cik") != body.cik:
            raise ValueError("SEC CIK mismatch")
        summary = summarize(document, cutoff)
        if summary["latest_fcf_status"] != "AVAILABLE" or summary["shares_status"] != "AVAILABLE":
            raise ValueError("Latest SEC FCF or shares are unavailable at the point-in-time cutoff")
        annual = summary["annual_fcf"][-1]
        shares = summary["shares"]
        debt = sec_net_debt(document, cutoff)
        if not annual["provenance_complete"] or not shares["provenance_complete"]:
            raise ValueError("SEC filing provenance is incomplete")
        if debt.get("status") != "AVAILABLE":
            raise ValueError("SEC net debt is unresolved at the point-in-time cutoff")

        observed_price = float(quote["close"])
        intrinsic_eur = None
        if body.currency == "USD":
            price_usd = observed_price
        else:
            # SEC statements and the DCF are in USD. Use the same ECB cutoff
            # path as the existing market DCF endpoint; staged MKD prices stay
            # visibly unverified and research-only.
            eur_per_usd = to_eur(1, "USD", price_day, observed_at)
            price_usd = observed_price / float(eur_per_usd)

        assumptions = {
            "free_cash_flow": annual["free_cash_flow_usd"],
            "growth": body.growth,
            "discount": body.discount,
            "terminal_growth": body.terminal_growth,
            "years": body.years,
            "net_debt": debt["value_usd"],
            "shares": shares["value"],
            "price": price_usd,
        }
        result = evaluate(assumptions)
        if body.currency == "EUR":
            intrinsic_eur = float(to_eur(result["intrinsic_per_share"], "USD", price_day, observed_at))
        return {
            **result,
            "instrument_id": str(body.instrument_id),
            "cik": str(body.cik),
            "currency": "USD",
            "price_currency": body.currency,
            "price_eur": observed_price if body.currency == "EUR" else None,
            "intrinsic_eur": intrinsic_eur,
            "price_source": "MKD_OBSERVED",
            "price_date": quote["date"],
            "price_quality": quote["quality_status"],
            "price_provider": quote.get("provider"),
            "published_at": quote.get("published_at"),
            "first_available_at": quote.get("first_available_at"),
            "observed_at": quote["observed_at"],
            "identity": confirmed,
            "research_sensitivity": {
                "years": 10, "assumptions": SCENARIOS,
                "results": sensitivity(annual["free_cash_flow_usd"], debt["value_usd"],
                                       shares["value"], price_usd),
                "paper_eligible": False,
            },
            "sec_receipt": document.get("local_sec_receipt"),
            "fundamentals_source": "SEC_COMPANYFACTS",
            "fundamentals_as_of": cutoff.isoformat(),
            "sec": {
                "entity_name": summary["entity_name"],
                "fcf": annual,
                "shares": shares,
                "net_debt": debt,
                "cache_file": Path(cache_file).name,
            },
            "fundamental_quality": fundamental_quality(document, cutoff),
            "paper_eligible": False,
            "reason": "MKD_STAGED_UNVERIFIED_RESEARCH_ONLY",
        }
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(503, "SEC or MKD source unavailable") from exc
    except (ValueError, ArithmeticError, TypeError, AttributeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/v1/dcf/sec")
def sec_dcf(_body: dict):
    raise HTTPException(422, "Un fichier SEC local et un prix manuel ne suffisent pas; utilisez le chemin SEC + MKD avec provenance")


@app.get("/v1/research/coverage")
def issuer_coverage():
    """Archived issuer coverage with no raw documents or financial values."""
    from .issuer_diagnostics import diagnostics
    report_dir = os.getenv("BUFFETTVALUE_REPORT_DIR")
    if report_dir:
        try:
            return diagnostics(report_dir)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError):
            pass
    raise HTTPException(503, "Research coverage unavailable or inconsistent")
