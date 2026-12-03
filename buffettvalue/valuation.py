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
    # This ratio describes the enterprise value bridge, before net debt. It is
    # not meaningful as a concentration measure for nonpositive cash flows.
    terminal_share = (terminal_present_value / enterprise_value
                      if free_cash_flow > 0 and enterprise_value > 0 else None)
    return {'intrinsic_per_share': intrinsic, 'margin_of_safety': margin,
            'projections': projections, 'forecast_present_value': present_value,
            'terminal_value': terminal_value, 'terminal_present_value': terminal_present_value,
            'enterprise_value': enterprise_value, 'equity_value': equity_value,
            'terminal_share_of_enterprise_value': terminal_share,
            'paper_eligible': False, 'reason': 'FINANCIALS_PUBLICATION_DATES_NOT_VERIFIED'}


def implied_growth(free_cash_flow, discount, terminal_growth, years, net_debt,
                   shares, price, *, lower=-0.99, upper=1.0):
    """Find the constant forecast growth implied by price within explicit bounds.

    This is a model inversion, not a forecast. A positive starting FCF makes
    intrinsic value strictly increasing over the allowed growth domain.
    """
    if (isinstance(lower, bool) or isinstance(upper, bool)
            or not isinstance(lower, (int, float)) or not isinstance(upper, (int, float))
            or not isfinite(lower) or not isfinite(upper) or lower <= -1 or lower >= upper):
        raise ValueError('invalid growth bounds')
    # Validate all inputs even if inversion is unavailable.
    dcf(free_cash_flow, 0, discount, terminal_growth, years, net_debt, shares, price)
    result = {'growth': None, 'lower_bound': lower, 'upper_bound': upper,
              'research_only': True}
    if free_cash_flow <= 0:
        return dict(result, status='NONPOSITIVE_FCF')
    try:
        low_value = dcf(free_cash_flow, lower, discount, terminal_growth, years,
                        net_debt, shares, price)['intrinsic_per_share']
        high_value = dcf(free_cash_flow, upper, discount, terminal_growth, years,
                         net_debt, shares, price)['intrinsic_per_share']
        if price < low_value:
            return dict(result, status='BELOW_RANGE')
        if price > high_value:
            return dict(result, status='ABOVE_RANGE')
        lo, hi = lower, upper
        for _ in range(60):
            mid = lo + (hi - lo) / 2
            value = dcf(free_cash_flow, mid, discount, terminal_growth, years,
                        net_debt, shares, price)['intrinsic_per_share']
            if value < price:
                lo = mid
            else:
                hi = mid
        return dict(result, status='AVAILABLE', growth=lo + (hi - lo) / 2)
    except ValueError as exc:
        if str(exc) != 'DCF calculation out of range':
            raise
        return dict(result, status='OUT_OF_RANGE')


def sensitivity(free_cash_flow, growth, discount, terminal_growth, years,
                net_debt, shares, price, *, growth_rates, discount_rates):
    """Evaluate a bounded growth/discount grid with all other inputs fixed."""
    dcf(free_cash_flow, growth, discount, terminal_growth, years, net_debt, shares, price)
    for rates in (growth_rates, discount_rates):
        if (not isinstance(rates, list) or not 1 <= len(rates) <= 10
                or any(type(rate) not in (int, float) or not isfinite(rate) for rate in rates)
                or any(a >= b for a, b in zip(rates, rates[1:]))):
            raise ValueError('sensitivity rates must be finite, strictly increasing lists of 1 to 10 numbers')
    rows = []
    for forecast_growth in growth_rates:
        cells = []
        for rate in discount_rates:
            if forecast_growth <= -1 or rate <= -1 or rate <= terminal_growth:
                cells.append({'status': 'INVALID_ASSUMPTIONS'})
                continue
            try:
                value = dcf(free_cash_flow, forecast_growth, rate, terminal_growth,
                            years, net_debt, shares, price)
            except ValueError as exc:
                if str(exc) != 'DCF calculation out of range':
                    raise
                cells.append({'status': 'OUT_OF_RANGE'})
                continue
            cells.append({'status': 'AVAILABLE',
                          'intrinsic_per_share': value['intrinsic_per_share'],
                          'margin_of_safety': value['margin_of_safety']})
        rows.append({'growth': forecast_growth, 'cells': cells})
    return {'discount_rates': discount_rates, 'rows': rows, 'research_only': True}
