"""V1 read-only research API. No order execution."""
from datetime import datetime, timezone, timedelta
from uuid import UUID
from typing import Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt, FiniteFloat
from .__main__ import evaluate
from .mkd_observations import observed_history
from .fx import to_eur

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
