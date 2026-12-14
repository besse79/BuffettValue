"""Publish aggregate metrics from immutable, exploratory portfolio simulations."""
from datetime import date
from decimal import Decimal
from math import isclose, isfinite

from .portfolio_research import Costs, INITIAL_CASH_EUR, number

REQUIRED = ("net_return", "gross_return", "equity_eur", "max_drawdown", "average_exposure",
            "turnover", "total_cost_eur", "fees_eur", "slippage_eur", "fx_cost_eur", "dividends_eur")
OPTIONAL = ("annualized_return", "sharpe", "sortino", "profit_factor", "win_rate", "average_holding_sessions")


def _require(ok):
    if not ok:
        raise ValueError("invalid portfolio research archive")


def _numeric(x):
    return type(x) in (float, int) and isfinite(x)


def _same(x, y):
    _require(_numeric(x) and isclose(x, float(y), abs_tol=1e-10, rel_tol=1e-10))


def _verified_metrics(item, fractional, as_of):
    _require(item["paper_eligible"] is False and item["status"] == "EXPLORATORY"
             and item["fractional"] is fractional and item["gross_basis"] == "SAME_TRADES_BEFORE_COSTS")
    _require(all(_numeric(item[key]) for key in REQUIRED))
    _require(all(_numeric(item[key]) or item[key] is None for key in OPTIONAL))
    start = date.fromisoformat(item["start"])
    _require(start < as_of and as_of.isoformat() == item["end"])
    count = item["transactions"]
    _require(type(count) is int and count == len(item["history"]))
    _require(type(item["closed_trades"]) is int and 0 <= item["closed_trades"] <= count // 2)
    _require(0 <= item["average_exposure"] <= 1 and 0 <= item["max_drawdown"] <= 1)
    _require(item["win_rate"] is None or 0 <= item["win_rate"] <= 1)
    _same(item["initial_eur"], INITIAL_CASH_EUR)

    volume = Decimal(0)
    previous = start
    opened = {}
    closed = 0
    for fill in item["history"]:
        day, decision = (date.fromisoformat(fill[k]) for k in ("execution", "signal"))
        _require(start <= decision < day <= as_of and previous <= day)
        previous = day
        key = fill["instrument"]
        qty, price, fx = (number(fill[k]) for k in ("quantity", "close_usd", "eur_per_usd"))
        _require(min(qty, price, fx) > 0 and qty == qty.quantize(Decimal(".000001") if fractional else Decimal(1)))
        if fill["reason"] == "VALUE":
            _require(key not in opened)
            opened[key] = qty
        else:
            _require(fill["reason"] in ("STOP", "CONVERGENCE") and opened.pop(key) == qty)
            closed += 1
        volume += qty * price * fx
    _require(sorted(opened) == item["open_positions"] and closed == item["closed_trades"])
    costs = Costs()
    fees = costs.fixed_eur * count + volume * costs.proportional
    total = fees + volume * (costs.slippage + costs.conversion)
    _same(item["turnover"], volume / INITIAL_CASH_EUR)
    _same(item["fees_eur"], fees)
    _same(item["fx_cost_eur"], volume * costs.conversion)
    _same(item["slippage_eur"], volume * costs.slippage)
    _same(item["total_cost_eur"], total)
    net = number(item["equity_eur"])
    _same(item["gross_equity_eur"], net + total)
    _same(item["net_return"], net / INITIAL_CASH_EUR - 1)
    _same(item["gross_return"], (net + total) / INITIAL_CASH_EUR - 1)
    metrics = {k: item[k] for k in REQUIRED + OPTIONAL + ("transactions", "closed_trades")}
    return dict(metrics, start=start.isoformat(), end=as_of.isoformat())


def research_windows(archive, as_of, valued):
    _require(archive["approved"] is False and archive["counts"]["latest"] == valued)
    windows = {}
    for period in ("1", "3", "6", "12", "24", "full"):
        data = archive["metrics"][period]
        if data == "INSUFFICIENT_HISTORY":
            windows[period] = None
            continue
        _require(_numeric(data["spy_eur"]))
        fraction = _verified_metrics(data["fractional"], True, as_of)
        whole = _verified_metrics(data["whole"], False, as_of)
        _require(fraction["start"] == whole["start"])
        windows[period] = dict(fractional=fraction, whole=whole, spy_eur=data["spy_eur"])
    return dict(status="EXPLORATORY", paper_eligible=False, approved=False, windows=windows)
