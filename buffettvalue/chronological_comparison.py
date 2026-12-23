"""Non-overlapping, fixed-policy research windows and a matched EUR SPY comparator.

The comparator buys at the second close, just as the earliest possible strategy
trade does. Gross distributions are accrued at ex-date and not reinvested.
Both portfolios are marked at the final close, without a fictitious exit.
"""
from datetime import date
from decimal import Decimal as D, ROUND_FLOOR

from .portfolio_research import Costs, INITIAL_CASH_EUR, number, simulate


def passive(sessions, spy_close, rates, dividends, *, fractional, costs):
    days = [date.fromisoformat(k) for k in sessions]
    if len(days) < 2 or days != sorted(set(days)) or type(fractional) is not bool:
        raise ValueError("ordered unique sessions and explicit sizing required")
    cash = peak = INITIAL_CASH_EUR
    income = units = drawdown = fees = D(0)
    for i, day in enumerate(sessions):
        fx, price = number(rates[day]), number(spy_close[day])
        if not fx or not price:
            raise ValueError("positive price and rate required")
        unit = price * fx
        income += units * number(dividends.get(day, 0)) * fx
        if i == 1:
            limit = (cash - costs.fixed_eur) / (unit * (1 + costs.variable))
            units = max(D(0), limit.quantize(D(".000001") if fractional else D(1),
                                             rounding=ROUND_FLOOR))
            if units:
                fees = costs.fixed_eur + units * unit * costs.variable
                cash -= units * unit + fees
                if cash < 0:
                    raise ValueError("negative cash")
        nav = cash + units * unit + income
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
    return dict(status="MARKED" if units else "UNAFFORDABLE", units=str(units),
                net_return=float(nav / INITIAL_CASH_EUR - 1), max_drawdown=float(drawdown),
                total_cost_eur=float(fees), dividends_eur=float(income), paper_eligible=False)


def compare(sessions, quotes, rates, valuations, dividends, spy_close, spy_dividends,
            *, fractional, costs=Costs(), width=63, folds=4):
    """Report separate cold starts. Never optimize or stitch the independent returns."""
    dates = [date.fromisoformat(k) for k in sessions]
    if (dates != sorted(set(dates)) or type(width) is not int or type(folds) is not int
            or width < 2 or folds < 1 or len(dates) < width * folds):
        raise ValueError("insufficient or invalid calendar")
    results = []
    for i in range(len(dates) - folds * width, len(dates), width):
        window = sessions[i:i + width]
        strategy = simulate(window, quotes, rates, valuations, dividends,
                            fractional=fractional, costs=costs)
        spy = passive(window, spy_close, rates, spy_dividends, fractional=fractional, costs=costs)
        excess = strategy["net_return"] - spy["net_return"] if spy["status"] == "MARKED" else None
        results.append(dict(strategy=strategy, spy=spy, excess=excess))
    return dict(windows=results, paper_eligible=False, point_in_time_certified=False,
                status="EXPLORATORY", sizing="fractional" if fractional else "whole")
