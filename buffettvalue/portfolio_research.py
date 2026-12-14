"""Chronological, USD multi-asset DCF research in EUR. No ledger, network or order API."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D, ROUND_FLOOR
from math import sqrt
from statistics import mean, stdev

from .valuation import MIN_MARGIN_OF_SAFETY, MIN_BUY_QUALITY_SCORE
from .paper_portfolio import (MAX_POSITIONS, MAX_POSITION_EQUITY_FRACTION,
                              MAX_TRADE_RISK_FRACTION, INITIAL_CASH_EUR)

ZERO = D(0)


def number(value):
    amount = D(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError("non-negative finite amount required")
    return amount


@dataclass(frozen=True)
class Costs:
    fixed_eur: D = D("0.50")
    slippage: D = D("0.001")
    conversion: D = D("0.001")
    proportional: D = ZERO

    def __post_init__(self):
        if any(not isinstance(x, D) or not x.is_finite() or x < 0
               for x in (self.fixed_eur, self.slippage, self.conversion, self.proportional)):
            raise ValueError("invalid cost")
        if self.variable >= 1:
            raise ValueError("invalid variable cost")

    @property
    def variable(self):
        return self.slippage + self.conversion + self.proportional


def _metrics(nav, pnl, exposure, holding, elapsed):
    gains = sum((x for x in pnl if x > 0), ZERO)
    losses = -sum((x for x in pnl if x < 0), ZERO)
    returns = [float(b/a-1) for a, b in zip(nav, nav[1:])]
    volatility = stdev(returns) if len(returns) > 1 else None
    downside = sqrt(mean(min(x, 0)**2 for x in returns))
    peak, drawdown = nav[0], ZERO
    for value in nav:
        peak = max(peak, value)
        drawdown = max(drawdown, 1-value/peak)
    return dict(net_return=float(nav[-1]/nav[0]-1), max_drawdown=float(drawdown),
                annualized_return=float(nav[-1]/nav[0])**(365/elapsed)-1 if elapsed >= 365 else None,
                sharpe=mean(returns)*sqrt(252)/volatility if volatility else None,
                sortino=mean(returns)*sqrt(252)/downside if downside else None,
                profit_factor=float(gains/losses) if losses else None,
                win_rate=sum(x > 0 for x in pnl)/len(pnl) if pnl else None,
                closed_trades=len(pnl), average_exposure=float(mean(exposure)),
                average_holding_sessions=mean(holding) if holding else None)


def simulate(sessions, quotes, rates, valuations, dividends, *, fractional, costs=Costs()):
    """Decide after close, execute at the next close. Use previously available EUR per USD.

    Inputs are keyed by session ISO date. Quotes, dividends and valuations then use the
    same instrument key. Only prior qualified research valuations enter the pending queue.
    Gross dividends are non-spendable receivables. Open positions are marked at the end.
    """
    dates = [date.fromisoformat(day) for day in sessions]
    if len(dates) < 2 or dates != sorted(set(dates)) or type(fractional) is not bool:
        raise ValueError("ordered unique sessions and explicit sizing required")
    initial = cash = INITIAL_CASH_EUR
    income = turnover = fees = ZERO
    positions, pending, log, nav, exposure, holding, pnl = {}, [], [], [], [], [], []
    for i, day in enumerate(sessions):
        fx = number(rates[day])
        if not fx:
            raise ValueError("invalid FX")
        def close(key):
            px = number(quotes[day][key])
            if not px:
                raise ValueError("invalid close")
            return px

        def invested():
            return sum((close(k)*p["qty"]*fx for k, p in positions.items()), ZERO)

        for key, pos in positions.items():
            accrual = pos["qty"]*number(dividends.get(day, {}).get(key, 0))*fx
            income += accrual
            pos["income"] += accrual
        for key, reason, target in pending:
            price = close(key)
            unit = price*fx
            if reason == "VALUE":
                if (len(positions) >= MAX_POSITIONS or key in positions
                        or price > target*(1-D(str(MIN_MARGIN_OF_SAFETY)))):
                    continue
                equity = cash + invested()
                buy = unit*(1+costs.variable)
                sell_stop = unit*D(".90")*(1-costs.variable)
                limit = min((min(cash, equity*MAX_POSITION_EQUITY_FRACTION)-costs.fixed_eur)/buy,
                            (equity*MAX_TRADE_RISK_FRACTION-2*costs.fixed_eur)/(buy-sell_stop))
                qty = limit.quantize(D(".000001") if fractional else D(1), rounding=ROUND_FLOOR)
                if qty <= 0:
                    continue
                debit = buy*qty + costs.fixed_eur
                cash -= debit
                positions[key] = dict(qty=qty, paid=debit, stop=price*D(".90"),
                                      target=target, income=ZERO, entry=i)
            else:
                pos = positions.pop(key)
                qty = pos["qty"]
                proceeds = qty*unit*(1-costs.variable)-costs.fixed_eur
                cash += proceeds
                pnl.append(proceeds-pos["paid"]+pos["income"])
                holding.append(i-pos["entry"])
            fees += costs.fixed_eur + qty*unit*costs.proportional
            turnover += qty*unit
            log.append(dict(signal=sessions[i-1], execution=day, instrument=key, reason=reason,
                            quantity=str(qty), close_usd=str(price), eur_per_usd=str(fx)))
        if cash < 0:
            raise ValueError("negative cash")
        pending = []
        for key, pos in positions.items():
            if close(key) <= pos["stop"]:
                pending.append((key, "STOP", None))
            elif close(key) >= pos["target"]:
                pending.append((key, "CONVERGENCE", None))
        candidates = []
        for key, item in valuations.get(day, {}).items():
            quality = item.get("quality")
            if key in positions or type(quality) not in (int, float) or not MIN_BUY_QUALITY_SCORE <= quality <= 6:
                continue
            if date.fromisoformat(item["available"]) >= dates[i] or item["same_filing"] is not True:
                continue
            target = number(item["intrinsic"])
            if target and 1-close(key)/target >= D(str(MIN_MARGIN_OF_SAFETY)):
                candidates.append((close(key)/target, key, target))
        pending.extend((key, "VALUE", target) for _, key, target in sorted(candidates))
        value = invested()
        nav.append(cash+income+value)
        exposure.append(value/nav[-1])
    # Add the realized charges back once, keeping the very same sizes and fills.
    # A separate zero-cost simulation can change sizing and is not this metric.
    charges = fees + turnover*(costs.slippage + costs.conversion)
    gross = nav[-1] + charges
    return dict(paper_eligible=False, status="EXPLORATORY", start=sessions[0], end=sessions[-1],
                gross_return=float(gross/initial-1), gross_equity_eur=float(gross),
                total_cost_eur=float(charges), initial_eur=float(initial),
                gross_basis="SAME_TRADES_BEFORE_COSTS",
                equity_eur=float(nav[-1]), fractional=fractional, transactions=len(log),
                history=log, open_positions=sorted(positions), pending_count=len(pending),
                turnover=float(turnover/initial), fees_eur=float(fees), dividends_eur=float(income),
                slippage_eur=float(turnover*costs.slippage), fx_cost_eur=float(turnover*costs.conversion),
                **_metrics(nav, pnl, exposure, holding, (dates[-1]-dates[0]).days))
