"""V1 read-only research API. No order execution."""
import os
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from uuid import UUID
from typing import Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt, FiniteFloat
from .__main__ import evaluate
from .mkd_observations import observed_history
from .fx import to_eur
from . import sec_download
from .sec import summarize, net_debt as sec_net_debt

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
    """Report RESEARCH_ONLY portfolio state without connecting or mutating a DB."""
    missing = []
    if not os.getenv("SEC_USER_AGENT", "").strip():
        missing.append("SEC_USER_AGENT contact is not configured; automatic SEC is fail-closed")
    missing.append("No PAPER PostgreSQL ledger is connected to this serving API")
    missing.append("No fully validated strategy signal is available for a simulation fill")
    return {
        "mode": "RESEARCH_ONLY",
        "paper_enabled": False,
        "paper_eligible": False,
        "initial_capital_eur": "500.00",
        "cash_eur": None,
        "equity_eur": None,
        "positions": [],
        "last_valuation": None,
        "ineligibility_reasons": missing,
        "data_notice": "MKD staged_unverified observations remain unverified and are never certified here.",
    }


@app.get("/health")
def health():
    return {"status":"ok","mode":"RESEARCH_ONLY","paper_enabled":False}

@app.post("/v1/dcf")
def calculate(body: Assumptions):
    try:
        return evaluate(body.model_dump())
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc

@app.post("/v1/dcf/market")
def market(body: MarketDCF):
    now = datetime.now(timezone.utc)
    try:
        doc = observed_history(str(body.instrument_id),currency=body.currency,start=now.date()-timedelta(days=4),end=now.date()-timedelta(days=1),as_of=now)
        if not doc["items"]:
            raise HTTPException(404,"No recent MKD observations")
        row = doc["items"][-1]
        data = body.assumptions.model_dump()
        data["price"] = float(row["close"])
        result = evaluate(data)
        from datetime import date
        day = date.fromisoformat(row["date"])
        return {**result,"instrument_id":str(body.instrument_id),"currency":body.currency,"price_source":"MKD_OBSERVED","price_date":row["date"],"price_eur":float(to_eur(data["price"],body.currency,day,now)),"intrinsic_eur":float(to_eur(result["intrinsic_per_share"],body.currency,day,now)),"fundamentals_source":"USER_ASSUMPTIONS","paper_eligible":False}
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422,str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503,"MKD unavailable") from exc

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


@app.post("/v1/dcf/sec-market")
def sec_market_dcf(body: AutomatedSecMarketDCF):
    """Fetch SEC Company Facts and a read-only MKD quote for a PIT research DCF."""
    now = datetime.now(timezone.utc)
    user_agent = os.getenv("SEC_USER_AGENT", "").strip()
    if not user_agent:
        raise HTTPException(503, "SEC_USER_AGENT is not configured")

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
            "fundamentals_source": "SEC_COMPANYFACTS",
            "fundamentals_as_of": cutoff.isoformat(),
            "sec": {
                "entity_name": summary["entity_name"],
                "fcf": annual,
                "shares": shares,
                "net_debt": debt,
                "cache_file": Path(cache_file).name,
            },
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
def sec_dcf(body: SecDCF):
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=1)
    try:
        summary = summarize(body.sec_document, cutoff)
        if summary["latest_fcf_status"] != "AVAILABLE" or summary["shares_status"] != "AVAILABLE":
            raise ValueError("Derniers FCF ou titres SEC indisponibles")
        annual = summary["annual_fcf"][-1]
        shares = summary["shares"]
        if not annual["provenance_complete"] or not shares["provenance_complete"]:
            raise ValueError("Provenance SEC incomplète")
        assumptions = body.model_dump(exclude={"sec_document"})
        assumptions.update(free_cash_flow=annual["free_cash_flow_usd"], shares=shares["value"])
        return {
            **evaluate(assumptions), "currency": "USD", "paper_eligible": False,
            "fundamentals_source": "SEC_COMPANYFACTS", "price_source": "USER_ASSUMPTIONS",
            "sec": {"entity_name": summary["entity_name"], "as_of": summary["as_of"],
                    "fcf": annual, "shares": shares},
        }
    except (ValueError, ArithmeticError, TypeError, AttributeError) as exc:
        raise HTTPException(422, str(exc)) from exc
