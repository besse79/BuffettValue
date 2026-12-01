"""Transparent DCF calculation; research only, not an execution signal."""
from math import isfinite


def dcf(free_cash_flow: float, growth: float, discount: float,
        terminal_growth: float, years: int, net_debt: float,
        shares: float, price: float) -> dict:
    values = (free_cash_flow, growth, discount, terminal_growth, net_debt, shares, price)
    if not all(not isinstance(x, bool) and isfinite(x) for x in values) or type(years) is not int or years < 1 or years > 15:
        raise ValueError('invalid inputs')
    if discount <= terminal_growth or discount <= -1 or growth <= -1 or terminal_growth <= -1 or shares <= 0 or price <= 0:
        raise ValueError('invalid DCF assumptions')
    fcf = free_cash_flow
    present_value = 0.0
    projections = []
    try:
        for year in range(1, years + 1):
            fcf *= 1 + growth
            discounted_fcf = fcf / (1 + discount) ** year
            if not isfinite(fcf) or not isfinite(discounted_fcf):
                raise ValueError('DCF calculation out of range')
            present_value += discounted_fcf
            projections.append({'year': year, 'free_cash_flow': fcf,
                                'present_value': discounted_fcf})
        terminal_value = fcf * (1 + terminal_growth) / (discount - terminal_growth)
        terminal_present_value = terminal_value / (1 + discount) ** years
        enterprise_value = present_value + terminal_present_value
        equity_value = enterprise_value - net_debt
        intrinsic = equity_value / shares
    except (OverflowError, ZeroDivisionError) as exc:
        raise ValueError('DCF calculation out of range') from exc
    if not all(isfinite(x) for x in (fcf, present_value, terminal_value, terminal_present_value, enterprise_value, equity_value, intrinsic)):
        raise ValueError('DCF calculation out of range')
    margin = 1 - price / intrinsic if intrinsic > 0 else None
    if margin is not None and not isfinite(margin):
        raise ValueError('DCF calculation out of range')
    return {'intrinsic_per_share': intrinsic, 'margin_of_safety': margin,
            'projections': projections, 'forecast_present_value': present_value,
            'terminal_value': terminal_value, 'terminal_present_value': terminal_present_value,
            'enterprise_value': enterprise_value, 'equity_value': equity_value,
            'paper_eligible': False, 'reason': 'FINANCIALS_PUBLICATION_DATES_NOT_VERIFIED'}
