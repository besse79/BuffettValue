"""Transparent DCF calculation; research only, not an execution signal."""
from math import isfinite
import re

MIN_BUY_QUALITY_SCORE = 4
MIN_MARGIN_OF_SAFETY = 0.25
_SEC_ACCESSION = re.compile(r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")


def dcf(free_cash_flow: float, growth: float, discount: float,
        terminal_growth: float, years: int, net_debt: float,
        shares: float, price: float, *, forecast=None) -> dict:
    values = (free_cash_flow, growth, discount, terminal_growth, net_debt, shares, price)
    if not all(not isinstance(x, bool) and isfinite(x) for x in values) or type(years) is not int or years < 1 or years > 15:
        raise ValueError('invalid inputs')
    if discount <= terminal_growth or discount <= -1 or growth <= -1 or terminal_growth <= -1 or shares <= 0 or price <= 0:
        raise ValueError('invalid DCF assumptions')
    if forecast is not None and (len(forecast) != years or growth != 0 or
            any(type(x) not in (int, float) or not isfinite(x) or x < 0 for x in forecast)):
        raise ValueError('invalid explicit forecast')
    fcf = free_cash_flow
    present_value = 0.0
    projections = []
    try:
        for year in range(1, years + 1):
            fcf = forecast[year - 1] if forecast is not None else fcf * (1 + growth)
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


def evaluate_dcf_scenarios(*, filed_inputs, price, quality_score,
                           quality_max_score, sec_cutoff, signal_at, scenarios):
    """Evaluate explicitly supplied DCF scenarios against BuffettValue's gates.

    This function deliberately supplies no growth, discount-rate, terminal-growth,
    or horizon defaults. Each scenario is a caller-visible assumption set. SEC
    FCF, shares, and net-debt values each carry their own filed date, period end,
    and SEC accession. All facts must be available by the stated cutoff and the
    cutoff must precede the signal date. A candidate passes the valuation gate
    only when every supplied scenario meets the existing 25% margin-of-safety
    rule; this function never authorizes or writes a PAPER trade.
    """
    from datetime import date, datetime, timezone

    if (type(quality_score) is not int or type(quality_max_score) is not int
            or quality_max_score != 6 or not 0 <= quality_score <= quality_max_score):
        raise ValueError("invalid quality score")
    try:
        cutoff = date.fromisoformat(sec_cutoff)
        signal = datetime.fromisoformat(signal_at.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("SEC cutoff and timezone-aware signal timestamp are required") from exc
    if (cutoff.isoformat() != sec_cutoff or signal.tzinfo is None
            or signal.utcoffset() is None):
        raise ValueError("invalid SEC cutoff or signal timestamp")
    signal = signal.astimezone(timezone.utc)
    if cutoff >= signal.date():
        raise ValueError("SEC cutoff must precede the signal UTC date")
    if not isinstance(filed_inputs, dict) or set(filed_inputs) != {
            "free_cash_flow", "shares", "net_debt"}:
        raise ValueError("FCF, shares, and net-debt filed inputs are required")
    normalized_inputs = {}
    for name, fact in filed_inputs.items():
        if not isinstance(fact, dict):
            raise ValueError(f"{name} filed input must be an object")
        try:
            filed = date.fromisoformat(fact["filed_at"])
            period_end = date.fromisoformat(fact["period_end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{name} requires filed_at and period_end dates") from exc
        accession = fact.get("accession")
        if (filed.isoformat() != fact["filed_at"]
                or period_end.isoformat() != fact["period_end"]
                or not isinstance(accession, str)
                or not _SEC_ACCESSION.fullmatch(accession)):
            raise ValueError(f"{name} requires valid SEC filing provenance")
        value = fact.get("value")
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not isfinite(value)):
            raise ValueError(f"{name} requires a finite filed value")
        if filed > cutoff or filed >= signal.date() or period_end > cutoff:
            raise ValueError(f"{name} fact is outside the SEC point-in-time cutoff")
        normalized_inputs[name] = {
            "value": value, "filed_at": filed.isoformat(),
            "period_end": period_end.isoformat(), "accession": accession,
        }
        if "components" in fact:
            if not isinstance(fact["components"], dict):
                raise ValueError(f"{name} filed components must be an object")
            normalized_inputs[name]["components"] = fact["components"]

    free_cash_flow = normalized_inputs["free_cash_flow"]["value"]
    shares = normalized_inputs["shares"]["value"]
    net_debt = normalized_inputs["net_debt"]["value"]
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 10:
        raise ValueError("one to ten explicit DCF scenarios are required")

    results = []
    names = set()
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            raise ValueError("each DCF scenario must be an object")
        name = scenario.get("name")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("each DCF scenario requires a unique name")
        names.add(name)
        required = ("growth", "discount", "terminal_growth", "years")
        if any(key not in scenario for key in required):
            raise ValueError("each DCF scenario requires explicit assumptions")
        valuation = dcf(free_cash_flow, scenario["growth"], scenario["discount"],
                        scenario["terminal_growth"], scenario["years"],
                        net_debt, shares, price)
        results.append({"name": name,
                        "assumptions": {key: scenario[key] for key in required},
                        "intrinsic_per_share": valuation["intrinsic_per_share"],
                        "margin_of_safety": valuation["margin_of_safety"],
                        "terminal_share_of_enterprise_value": valuation[
                            "terminal_share_of_enterprise_value"]})

    margins = [row["margin_of_safety"] for row in results]
    worst_margin = min(margins) if all(value is not None for value in margins) else None
    quality_pass = quality_score >= MIN_BUY_QUALITY_SCORE
    valuation_pass = (worst_margin is not None
                      and worst_margin >= MIN_MARGIN_OF_SAFETY)
    return {
        "status": "RESEARCH_GATES_PASSED" if quality_pass and valuation_pass else "EXCLUDED",
        "reason": None if quality_pass and valuation_pass else (
            "QUALITY_SCORE_BELOW_MINIMUM" if not quality_pass else
            "DCF_SCENARIO_MARGIN_OF_SAFETY_BELOW_MINIMUM"),
        "quality_score": quality_score,
        "quality_max_score": quality_max_score,
        "minimum_quality_score": MIN_BUY_QUALITY_SCORE,
        "minimum_margin_of_safety": MIN_MARGIN_OF_SAFETY,
        "worst_case_margin_of_safety": worst_margin,
        "sec_cutoff": cutoff.isoformat(),
        "filed_inputs": normalized_inputs,
        "signal_at": signal.isoformat(),
        "scenarios": results,
        "signal_generated": False,
        "paper_eligible": False,
        "live_execution_authorized": False,
        "research_only": True,
    }
