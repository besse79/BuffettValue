"""Local, unverified SEC/price research; no execution or certified backtest."""
from bisect import bisect_left
from datetime import date, timedelta
from math import expm1, isfinite, log

from .sec import summarize, net_debt as sec_net_debt
from .valuation import dcf, implied_growth


def quality_score(annual_fcf):
    """Score FCF persistence and growth; require five consecutive fiscal periods."""
    rows = annual_fcf[-5:]
    if len(rows) != 5:
        return {"score": None, "reason": "INSUFFICIENT_HISTORY"}
    try:
        ends = [date.fromisoformat(row["period_end"]) for row in rows]
    except (KeyError, TypeError, ValueError):
        return {"score": None, "reason": "NONCONSECUTIVE_HISTORY"}
    if any(not 330 <= (b - a).days <= 400 for a, b in zip(ends, ends[1:])):
        return {"score": None, "reason": "NONCONSECUTIVE_HISTORY"}
    # End dates alone cannot establish continuity: a shortened fiscal period
    # may leave a gap even when adjacent year ends are roughly a year apart.
    try:
        starts = [date.fromisoformat(row["period_start"]) for row in rows]
    except (KeyError, TypeError, ValueError):
        return {"score": None, "reason": "NONCONSECUTIVE_HISTORY"}
    if (any(not 330 <= (end - start).days <= 380 for start, end in zip(starts, ends))
            or any((start - end).days != 1 for end, start in zip(ends, starts[1:]))):
        return {"score": None, "reason": "NONCONSECUTIVE_HISTORY"}
    try:
        values = [row["free_cash_flow_usd"] for row in rows]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not isfinite(value) for value in values):
            return {"score": None, "reason": "INVALID_FCF"}
    except (KeyError, TypeError, OverflowError):
        return {"score": None, "reason": "INVALID_FCF"}
    positive = sum(value > 0 for value in values)
    # Summing scaled terms avoids overflow for large, finite observations.
    mean_fcf = sum(value / 5 for value in values)
    longest_nonpositive_streak = streak = 0
    for value in values:
        streak = streak + 1 if value <= 0 else 0
        longest_nonpositive_streak = max(longest_nonpositive_streak, streak)
    longest_decline_streak = decline_streak = 0
    for previous, current in zip(values, values[1:]):
        decline_streak = decline_streak + 1 if current < previous else 0
        longest_decline_streak = max(longest_decline_streak, decline_streak)
    # Five points for positive years and one for growth from first to last.
    evidence = []
    for row, value in zip(rows, values):
        item = {key: row[key] for key in (
            "period_start", "period_end", "free_cash_flow_usd",
            "operating_filed", "capex_filed", "accession", "provenance_complete"
        ) if key in row}
        item["positive_fcf_point"] = int(value > 0)
        evidence.append(item)
    return {"score": positive + int(values[-1] > values[0]),
            "max_score": 6, "positive_fcf_years": positive,
            "fcf_grew": values[-1] > values[0],
            "growth_point": int(values[-1] > values[0]),
            "resilience": {"mean_fcf_usd": mean_fcf,
                           "median_fcf_usd": sorted(values)[2],
                           "minimum_fcf_usd": min(values),
                           "maximum_fcf_usd": max(values),
                           "nonpositive_fcf_years": 5 - positive,
                           "fcf_improvement_years": sum(b > a for a, b in zip(values, values[1:])),
                           "longest_nonpositive_streak": longest_nonpositive_streak,
                           "longest_fcf_decline_streak": longest_decline_streak},
            "evidence": evidence}


def _return_distribution(returns):
    """Describe observed interval returns without implying a portfolio."""
    ordered = sorted(returns)
    count = len(ordered)
    if not count:
        return {"intervals": 0, "minimum": None, "median": None, "maximum": None,
                "negative": 0, "zero": 0, "positive": 0}
    middle = count // 2
    # Halve before adding to avoid overflow for large finite values.
    median = (ordered[middle] if count % 2 else
              ordered[middle - 1] / 2 + ordered[middle] / 2)
    return {"intervals": count, "minimum": ordered[0], "median": median,
            "maximum": ordered[-1], "negative": sum(value < 0 for value in ordered),
            "zero": sum(value == 0 for value in ordered),
            "positive": sum(value > 0 for value in ordered)}


def _paired_benchmark_distributions(matched):
    """Describe only intervals with both asset and benchmark endpoints."""
    return {name: _return_distribution([row[index] for row in matched])
            for index, name in enumerate(("asset_return_distribution",
                                          "benchmark_return_distribution",
                                          "excess_return_distribution"))}


def _parse_prices(prices):
    if not isinstance(prices, list) or len(prices) < 2:
        raise ValueError("at least two price observations required")
    parsed = []
    for row in prices:
        try:
            day = date.fromisoformat(row["date"])
            price = row["price"]
            if row["currency"] != "USD" or isinstance(price, bool) or not isinstance(price, (int, float)) or not isfinite(price) or price <= 0:
                raise ValueError("invalid USD price")
            if day == date.min:
                raise ValueError("price date is too early")
            if parsed and day <= parsed[-1][0]:
                raise ValueError("prices must be strictly chronological")
            parsed.append((day, price))
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid price observation") from exc
    return parsed


def _split_factor(splits, start, end):
    """Number of ending shares per starting share for splits in (start, end]."""
    factor = 1.0
    for effective, ratio in splits or ():
        if start < effective <= end:
            factor *= ratio
            if not isfinite(factor) or factor <= 0:
                raise ValueError("split-adjusted return out of range")
    return factor


def _split_return(start_price, end_price, splits, start, end):
    value = end_price / start_price * _split_factor(splits, start, end) - 1
    if not isfinite(value):
        raise ValueError("split-adjusted return out of range")
    return value


def backtest(document, prices, *, growth, discount, terminal_growth, years, net_debt_usd,
             max_fcf_age_days=550, max_shares_age_days=550,
             net_debt_history=None, max_net_debt_age_days=None, net_debt_source=None,
             assumptions_history=None, max_assumptions_age_days=None, dcf_scenarios=None,
             sec_filing_lag_days=1, fcf_basis="latest", share_splits=None):
    """Value each USD observation using filings available before that date.

    Adjacent price returns are descriptive only: no portfolio, trades, or claim
    that the supplied historical observations were available point in time.
    """
    if fcf_basis not in ("latest", "five_year_average", "five_year_median", "five_year_minimum"):
        raise ValueError("invalid fcf_basis")
    if not isinstance(prices, list) or len(prices) < 2:
        raise ValueError("at least two price observations required")
    if type(sec_filing_lag_days) is not int or sec_filing_lag_days < 1:
        raise ValueError("sec_filing_lag_days must be a positive integer")
    for age in (max_fcf_age_days, max_shares_age_days):
        if type(age) is not int or age < 0:
            raise ValueError("freshness limits must be non-negative integers")
    if net_debt_source not in (None, "SEC") or (net_debt_source is not None and net_debt_history is not None):
        raise ValueError("invalid or conflicting net debt source")
    if max_net_debt_age_days is not None and (type(max_net_debt_age_days) is not int or max_net_debt_age_days < 0 or (net_debt_history is None and net_debt_source is None)):
        raise ValueError("max_net_debt_age_days requires a history and a non-negative integer")
    if max_assumptions_age_days is not None and (type(max_assumptions_age_days) is not int or max_assumptions_age_days < 0 or assumptions_history is None):
        raise ValueError("max_assumptions_age_days requires a history and a non-negative integer")
    # Validate assumptions even when no filing is available for valuation.
    dcf(1, growth, discount, terminal_growth, years, net_debt_usd, 1, 1)
    scenarios = None
    if dcf_scenarios is not None:
        if not isinstance(dcf_scenarios, list) or not 1 <= len(dcf_scenarios) <= 20:
            raise ValueError("dcf_scenarios must contain between 1 and 20 scenarios")
        scenarios = []
        names = set()
        for scenario in dcf_scenarios:
            if (not isinstance(scenario, dict) or
                    set(scenario) != {"name", "growth", "discount", "terminal_growth", "years"}):
                raise ValueError("invalid DCF scenario")
            name = scenario["name"]
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError("scenario names must be nonempty and unique")
            values = tuple(scenario[key] for key in ("growth", "discount", "terminal_growth", "years"))
            try:
                dcf(1, *values, 0, 1, 1)
            except (TypeError, OverflowError) as exc:
                raise ValueError("invalid DCF scenario") from exc
            names.add(name)
            scenarios.append((name, values))
    assumption_rows = None
    if assumptions_history is not None:
        if not isinstance(assumptions_history, list):
            raise ValueError("assumptions_history must be a list")
        assumption_rows = []
        for row in assumptions_history:
            try:
                if not isinstance(row, dict) or set(row) != {"available_date", "growth", "discount", "terminal_growth", "years"}:
                    raise ValueError("invalid assumption observation")
                available = date.fromisoformat(row["available_date"])
                if assumption_rows and available <= assumption_rows[-1][0]:
                    raise ValueError("assumptions must be strictly chronological")
                values = (row["growth"], row["discount"], row["terminal_growth"], row["years"])
                dcf(1, *values, 0, 1, 1)
                assumption_rows.append((available, values))
            except (KeyError, TypeError, OverflowError) as exc:
                raise ValueError("invalid assumption observation") from exc
    assumption_dates = [item[0] for item in assumption_rows] if assumption_rows is not None else None
    debt_rows = None
    if net_debt_history is not None:
        if not isinstance(net_debt_history, list):
            raise ValueError("net_debt_history must be a list")
        debt_rows = []
        for row in net_debt_history:
            try:
                available = date.fromisoformat(row["available_date"])
                value = row["net_debt_usd"]
                if (row["currency"] != "USD" or isinstance(value, bool)
                        or not isinstance(value, (int, float)) or not isfinite(value)
                        or (debt_rows and available <= debt_rows[-1][0])):
                    raise ValueError("invalid net debt observation")
                debt_rows.append((available, value))
            except (KeyError, TypeError, OverflowError) as exc:
                raise ValueError("invalid net debt observation") from exc
    debt_dates = [item[0] for item in debt_rows] if debt_rows is not None else None
    splits = None
    if share_splits is not None:
        if not isinstance(share_splits, list):
            raise ValueError("share_splits must be a list")
        splits = []
        for row in share_splits:
            try:
                if not isinstance(row, dict) or set(row) != {"effective_date", "ratio"}:
                    raise ValueError("invalid share split")
                effective = date.fromisoformat(row["effective_date"])
                ratio = row["ratio"]
                if (isinstance(ratio, bool) or not isinstance(ratio, (int, float))
                        or not isfinite(ratio) or ratio <= 0
                        or (splits and effective <= splits[-1][0])):
                    raise ValueError("invalid share split")
                splits.append((effective, ratio))
            except (TypeError, OverflowError) as exc:
                raise ValueError("invalid share split") from exc
    parsed = _parse_prices(prices)
    observations = []
    for index, (day, price) in enumerate(parsed):
        if sec_filing_lag_days >= day.toordinal():
            raise ValueError("SEC filing lag precedes the supported date range")
        cutoff = day - timedelta(days=sec_filing_lag_days)
        fundamentals = summarize(document, cutoff)
        annual = fundamentals["annual_fcf"]
        shares = fundamentals["shares"]
        fcf_age = (day - date.fromisoformat(annual[-1]["period_end"])).days if annual else None
        shares_age = (day - date.fromisoformat(shares["end"])).days if shares else None
        fcf_status = ("UNRESOLVED" if fundamentals["latest_fcf_status"] == "UNRESOLVED" else
                      "MISSING" if fcf_age is None else
                      "STALE" if fcf_age > max_fcf_age_days else "FRESH")
        shares_status = ("UNRESOLVED" if fundamentals["shares_status"] == "UNRESOLVED" else
                         "MISSING" if shares_age is None else
                         "STALE" if shares_age > max_shares_age_days else "FRESH")
        quality = quality_score(annual) if fcf_status == "FRESH" else {
            "score": None, "reason": ("UNRESOLVED_FCF" if fcf_status == "UNRESOLVED" else
                                      "STALE_FCF" if fcf_status == "STALE" else "INSUFFICIENT_HISTORY")}
        basis_value = annual[-1]["free_cash_flow_usd"] if fcf_status == "FRESH" else None
        basis_periods = [annual[-1]["period_end"]] if basis_value is not None else []
        if fcf_basis != "latest":
            basis_value = None
            basis_periods = []
            if quality.get("score") is not None:
                basis_periods = [row["period_end"] for row in annual[-5:]]
                values = [row["free_cash_flow_usd"] for row in annual[-5:]]
                if fcf_basis == "five_year_average":
                    basis_value = sum(value / 5 for value in values)
                elif fcf_basis == "five_year_median":
                    basis_value = sorted(values)[2]
                else:
                    basis_value = min(values)
                if not isfinite(basis_value):
                    basis_value = None
        debt = net_debt_usd
        debt_date = None
        sec_debt = None
        if net_debt_source == "SEC":
            sec_debt = sec_net_debt(document, cutoff)
            debt = sec_debt.get("value_usd")
        if debt_rows is not None:
            position = bisect_left(debt_dates, day) - 1
            debt = debt_rows[position][1] if position >= 0 else None
            debt_date = debt_rows[position][0].isoformat() if position >= 0 else None
        debt_age = ((day - date.fromisoformat(sec_debt["period_end"])).days
                    if sec_debt is not None and "period_end" in sec_debt else
                    (day - debt_rows[position][0]).days if debt_rows is not None and position >= 0 else None)
        debt_stale = debt_age is not None and max_net_debt_age_days is not None and debt_age > max_net_debt_age_days
        valuation = None
        assumptions = (growth, discount, terminal_growth, years)
        assumption_date = None
        if assumption_rows is not None:
            position_assumptions = bisect_left(assumption_dates, day) - 1
            assumptions = assumption_rows[position_assumptions][1] if position_assumptions >= 0 else None
            assumption_date = assumption_rows[position_assumptions][0].isoformat() if position_assumptions >= 0 else None
        assumption_age = ((day - assumption_rows[position_assumptions][0]).days
                          if assumption_rows is not None and position_assumptions >= 0 else None)
        assumptions_stale = (assumption_age is not None and max_assumptions_age_days is not None
                             and assumption_age > max_assumptions_age_days)
        adjusted_shares = shares["value"] if shares is not None else None
        applied_splits = []
        shares_out_of_range = False
        if splits is not None and adjusted_shares is not None:
            shares_date = date.fromisoformat(shares["end"])
            for effective, ratio in splits:
                if shares_date < effective <= day:
                    adjusted_shares *= ratio
                    applied_splits.append({"effective_date": effective.isoformat(), "ratio": ratio})
                    if not isfinite(adjusted_shares) or adjusted_shares <= 0:
                        shares_out_of_range = True
                        adjusted_shares = None
                        break
        blockers = []
        if shares_out_of_range:
            blockers.append("ADJUSTED_SHARES_OUT_OF_RANGE")
        if fcf_status != "FRESH":
            blockers.append("FCF_" + fcf_status)
        if fcf_basis != "latest" and fcf_status == "FRESH" and basis_value is None:
            blockers.append("FCF_BASIS_UNAVAILABLE")
        if shares_status != "FRESH":
            blockers.append("SHARES_" + shares_status)
        if assumptions is None:
            blockers.append("ASSUMPTIONS_MISSING")
        elif assumptions_stale:
            blockers.append("ASSUMPTIONS_STALE")
        if sec_debt is not None and sec_debt["status"] != "AVAILABLE":
            blockers.append("NET_DEBT_" + sec_debt["status"])
        elif debt is None:
            blockers.append("NET_DEBT_MISSING")
        elif debt_stale:
            blockers.append("NET_DEBT_STALE")
        if assumptions is not None and not assumptions_stale and not debt_stale and basis_value is not None and fcf_status == "FRESH" and shares_status == "FRESH" and adjusted_shares is not None and debt is not None:
            try:
                valuation = dcf(basis_value, *assumptions, debt,
                                adjusted_shares, price)
            except ValueError as exc:
                if str(exc) != "DCF calculation out of range":
                    raise
                blockers.append("DCF_OUT_OF_RANGE")
        next_return = (_split_return(price, parsed[index + 1][1], splits, day, parsed[index + 1][0])
                       if index + 1 < len(parsed) else None)
        if next_return is not None and not isfinite(next_return):
            raise ValueError("non-finite price return")
        observations.append({"date": day.isoformat(), "price_usd": price,
                             "fundamentals_as_of": fundamentals["as_of"],
                             "annual_fcf": annual, "shares": fundamentals["shares"],
                             "quality": quality, "dcf": valuation, "dcf_blockers": blockers,
                             "freshness": {"fcf_status": fcf_status, "fcf_age_days": fcf_age,
                                           "shares_status": shares_status, "shares_age_days": shares_age},
                             "next_price_return": next_return})
        if splits is not None:
            observations[-1]["share_adjustment"] = {
                "reported_shares": shares["value"] if shares is not None else None,
                "adjusted_shares": adjusted_shares, "applied_splits": applied_splits,
                "status": "OUT_OF_RANGE" if shares_out_of_range else
                          "AVAILABLE" if adjusted_shares is not None else "MISSING"}
        if fcf_basis != "latest":
            observations[-1]["fcf_basis"] = {"method": fcf_basis, "value_usd": basis_value,
                                              "period_ends": basis_periods}
        # Invert only the same admissible inputs used by the base DCF.  This
        # does not participate in the screen or use future price observations.
        if valuation is not None:
            try:
                observations[-1]["implied_growth"] = implied_growth(
                    basis_value, assumptions[1], assumptions[2],
                    assumptions[3], debt, adjusted_shares, price)
            except ValueError as exc:
                if str(exc) != "DCF calculation out of range":
                    raise
                observations[-1]["implied_growth"] = {"status": "OUT_OF_RANGE", "growth": None,
                    "lower_bound": -0.99, "upper_bound": 1.0, "research_only": True}
        else:
            observations[-1]["implied_growth"] = None
        if scenarios is not None:
            scenario_results = []
            for name, values in scenarios:
                scenario_dcf = None
                # A numerical failure in the base case does not make the
                # underlying inputs unavailable to a different scenario.
                inputs_available = not any(b != "DCF_OUT_OF_RANGE" for b in blockers)
                status = "AVAILABLE" if inputs_available else "BLOCKED"
                if inputs_available:
                    try:
                        scenario_dcf = dcf(basis_value, *values,
                                           debt, adjusted_shares, price)
                    except ValueError as exc:
                        if str(exc) != "DCF calculation out of range":
                            raise
                        status = "OUT_OF_RANGE"
                scenario_results.append({"name": name, "growth": values[0],
                    "discount": values[1], "terminal_growth": values[2],
                    "years": values[3], "dcf": scenario_dcf, "status": status})
            observations[-1]["dcf_scenarios"] = scenario_results
            available = [item for item in scenario_results if item["status"] == "AVAILABLE"]
            values = [item["dcf"]["intrinsic_per_share"] for item in available]
            minimum = min(values) if values else None
            maximum = max(values) if values else None
            observations[-1]["dcf_scenario_range"] = {
                "available": len(available),
                "blocked": sum(item["status"] == "BLOCKED" for item in scenario_results),
                "out_of_range": sum(item["status"] == "OUT_OF_RANGE" for item in scenario_results),
                "minimum_per_share": minimum,
                "maximum_per_share": maximum,
                "minimum_scenarios": [item["name"] for item in available
                                      if item["dcf"]["intrinsic_per_share"] == minimum],
                "maximum_scenarios": [item["name"] for item in available
                                      if item["dcf"]["intrinsic_per_share"] == maximum],
            }
        if assumption_rows is not None:
            observations[-1]["dcf_assumptions"] = ({"status": "STALE" if assumptions_stale else "AVAILABLE", "available_date": assumption_date,
                "age_days": assumption_age,
                "growth": assumptions[0], "discount": assumptions[1],
                "terminal_growth": assumptions[2], "years": assumptions[3]}
                if assumptions is not None else {"status": "MISSING", "available_date": None, "age_days": None})
        if debt_rows is not None:
            observations[-1]["net_debt"] = {"value_usd": debt, "available_date": debt_date,
                                             "status": "STALE" if debt_stale else "AVAILABLE" if debt is not None else "MISSING",
                                             "age_days": debt_age}
        elif sec_debt is not None:
            observations[-1]["net_debt"] = dict(sec_debt, age_days=debt_age)
            if debt_stale and sec_debt["status"] == "AVAILABLE":
                observations[-1]["net_debt"]["status"] = "STALE"
    return {"source": "LOCAL_UNVERIFIED_INPUTS", "currency": "USD",
            "research_only": True, "point_in_time_verified": False,
            "paper_eligible": False, "sec_filing_lag_days": sec_filing_lag_days,
            "freshness_limits_days": {"fcf": max_fcf_age_days, "shares": max_shares_age_days},
            "observations": observations}


def screen_backtest(document, prices, *, growth, discount, terminal_growth, years,
                    net_debt_usd, min_quality, min_margin,
                    max_fcf_age_days=550, max_shares_age_days=550,
                    forward_days=None, max_forward_delay_days=None,
                    benchmark_prices=None, net_debt_history=None, max_net_debt_age_days=None,
                    net_debt_source=None, assumptions_history=None, max_assumptions_age_days=None,
                    dcf_scenarios=None, evaluation_start=None, evaluation_end=None,
                    sec_filing_lag_days=1, fcf_basis="latest", cash_distributions=None,
                    one_way_cost_bps=None, observed_drawdown=False,
                    annualized_returns=False, require_filing_provenance=False, share_splits=None,
                    max_terminal_share=None, max_nonpositive_fcf_streak=None,
                    min_positive_fcf_years=None, min_fcf_improvement_years=None,
                    max_fcf_decline_streak=None):
    """Evaluate a fixed screen against the next observed price interval.

    This is a sequence of hypothetical, independent observations, not a
    portfolio simulation. Unavailable fundamentals produce no decision.
    """
    if type(min_quality) is not int or not 0 <= min_quality <= 6:
        raise ValueError("min_quality must be an integer between 0 and 6")
    if type(observed_drawdown) is not bool:
        raise ValueError("observed_drawdown must be a boolean")
    if type(annualized_returns) is not bool:
        raise ValueError("annualized_returns must be a boolean")
    if type(require_filing_provenance) is not bool:
        raise ValueError("require_filing_provenance must be a boolean")
    if (isinstance(min_margin, bool) or not isinstance(min_margin, (int, float))
            or not isfinite(min_margin) or not 0 <= min_margin < 1):
        raise ValueError("min_margin must be between 0 inclusive and 1 exclusive")
    if max_terminal_share is not None and (isinstance(max_terminal_share, bool)
            or not isinstance(max_terminal_share, (int, float))
            or not isfinite(max_terminal_share) or not 0 <= max_terminal_share <= 1):
        raise ValueError("max_terminal_share must be between 0 and 1 inclusive")
    if max_nonpositive_fcf_streak is not None and (type(max_nonpositive_fcf_streak) is not int
            or not 0 <= max_nonpositive_fcf_streak <= 5):
        raise ValueError("max_nonpositive_fcf_streak must be an integer between 0 and 5")
    if min_positive_fcf_years is not None and (type(min_positive_fcf_years) is not int
            or not 0 <= min_positive_fcf_years <= 5):
        raise ValueError("min_positive_fcf_years must be an integer between 0 and 5")
    if max_fcf_decline_streak is not None and (type(max_fcf_decline_streak) is not int
            or not 0 <= max_fcf_decline_streak <= 4):
        raise ValueError("max_fcf_decline_streak must be an integer between 0 and 4")
    if min_fcf_improvement_years is not None and (type(min_fcf_improvement_years) is not int
            or not 0 <= min_fcf_improvement_years <= 4):
        raise ValueError("min_fcf_improvement_years must be an integer between 0 and 4")
    if (forward_days is None) != (max_forward_delay_days is None):
        raise ValueError("forward_days and max_forward_delay_days must be supplied together")
    if forward_days is not None and (type(forward_days) is not int or forward_days < 1
                                     or type(max_forward_delay_days) is not int
                                     or max_forward_delay_days < 0):
        raise ValueError("invalid forward horizon")
    if one_way_cost_bps is not None and (isinstance(one_way_cost_bps, bool)
            or not isinstance(one_way_cost_bps, (int, float))
            or not isfinite(one_way_cost_bps) or not 0 <= one_way_cost_bps < 10000):
        raise ValueError("one_way_cost_bps must be finite and between 0 and 10000 exclusive")
    # Restrict the input before calculating returns so an endpoint outside the
    # evaluation period cannot leak into its statistics.
    if evaluation_start is not None or evaluation_end is not None:
        try:
            start = date.fromisoformat(evaluation_start) if evaluation_start is not None else None
            end = date.fromisoformat(evaluation_end) if evaluation_end is not None else None
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid evaluation window") from exc
        if start is not None and end is not None and start > end:
            raise ValueError("invalid evaluation window")
        # Validate the entire input first, including observations outside the
        # window, so filtering cannot hide malformed or unordered prices.
        _parse_prices(prices)
        prices = [row for row in prices if (start is None or date.fromisoformat(row["date"]) >= start)
                  and (end is None or date.fromisoformat(row["date"]) <= end)]
    distributions = None
    if cash_distributions is not None:
        if not isinstance(cash_distributions, list):
            raise ValueError("cash_distributions must be a list")
        distributions = []
        for row in cash_distributions:
            try:
                if not isinstance(row, dict) or set(row) != {"date", "amount", "currency"}:
                    raise ValueError("invalid cash distribution")
                day = date.fromisoformat(row["date"])
                amount = row["amount"]
                if (row["currency"] != "USD" or isinstance(amount, bool)
                        or not isinstance(amount, (int, float)) or not isfinite(amount)
                        or amount < 0 or (distributions and day <= distributions[-1][0])):
                    raise ValueError("invalid cash distribution")
                distributions.append((day, amount))
            except (TypeError, KeyError, OverflowError) as exc:
                raise ValueError("invalid cash distribution") from exc
    benchmark = None
    if benchmark_prices is not None:
        if not isinstance(benchmark_prices, list):
            raise ValueError("benchmark_prices must be a list")
        benchmark = {}
        previous = None
        for row in benchmark_prices:
            try:
                day = date.fromisoformat(row["date"])
                price = row["price"]
                if (row["currency"] != "USD" or isinstance(price, bool)
                        or not isinstance(price, (int, float)) or not isfinite(price)
                        or price <= 0 or (previous is not None and day <= previous)):
                    raise ValueError("invalid benchmark observation")
                benchmark[day.isoformat()] = price
                previous = day
            except (KeyError, TypeError, OverflowError) as exc:
                raise ValueError("invalid benchmark observation") from exc
    result = backtest(document, prices, growth=growth, discount=discount,
                      terminal_growth=terminal_growth, years=years,
                      net_debt_usd=net_debt_usd, max_fcf_age_days=max_fcf_age_days,
                      max_shares_age_days=max_shares_age_days,
                      net_debt_history=net_debt_history,
                      max_net_debt_age_days=max_net_debt_age_days,
                      net_debt_source=net_debt_source, assumptions_history=assumptions_history,
                      max_assumptions_age_days=max_assumptions_age_days,
                      dcf_scenarios=dcf_scenarios, sec_filing_lag_days=sec_filing_lag_days,
                      fcf_basis=fcf_basis, share_splits=share_splits)
    if evaluation_start is not None or evaluation_end is not None:
        result["evaluation_window"] = {"start": start.isoformat() if start else None,
                                       "end": end.isoformat() if end else None}
    return_splits = [(date.fromisoformat(row["effective_date"]), row["ratio"])
                     for row in share_splits] if share_splits is not None else []
    eligible_returns = []
    rejected_returns = []
    rejected_without_return = 0
    rejected_matched = []
    rejected_unmatched = 0
    selected_without_return = 0
    matched_returns = []
    unmatched_benchmark = 0
    observations = result["observations"]
    non_overlapping_returns = []
    non_overlapping_matched = []
    non_overlapping_skipped = 0
    last_endpoint = None
    days = [date.fromisoformat(row["date"]).toordinal() for row in observations]
    cost_selected = []
    cost_rejected = []
    selected_total_returns = []
    rejected_total_returns = []
    drawdowns = {True: [], False: []}
    annualized = {True: [], False: []}
    annualized_out_of_range = {True: 0, False: 0}
    for index, observation in enumerate(observations):
        score = observation["quality"]["score"]
        valuation = observation["dcf"]
        margin = valuation["margin_of_safety"] if valuation else None
        terminal_share = valuation["terminal_share_of_enterprise_value"] if valuation else None
        streak = observation["quality"].get("resilience", {}).get("longest_nonpositive_streak")
        positive_years = observation["quality"].get("positive_fcf_years")
        improvement_years = observation["quality"].get("resilience", {}).get("fcf_improvement_years")
        decline_streak = observation["quality"].get("resilience", {}).get("longest_fcf_decline_streak")
        evidence = observation["quality"].get("evidence", [])
        missing_fcf_provenance = (require_filing_provenance and score is not None
                                  and any(item.get("provenance_complete") is not True
                                          for item in evidence))
        missing_shares_provenance = (require_filing_provenance and observation["shares"] is not None
                                     and observation["shares"].get("provenance_complete") is not True)
        if (score is None or margin is None or missing_fcf_provenance or missing_shares_provenance
                or (max_terminal_share is not None and terminal_share is None)):
            selected = None
        else:
            selected = (score >= min_quality and margin >= min_margin and
                        (max_terminal_share is None or terminal_share <= max_terminal_share) and
                        (max_nonpositive_fcf_streak is None or streak <= max_nonpositive_fcf_streak) and
                        (min_positive_fcf_years is None or positive_years >= min_positive_fcf_years) and
                        (min_fcf_improvement_years is None or improvement_years >= min_fcf_improvement_years) and
                        (max_fcf_decline_streak is None or decline_streak <= max_fcf_decline_streak))
        observation["screen_selected"] = selected
        reasons = []
        if missing_fcf_provenance:
            reasons.append("FCF_PROVENANCE_INCOMPLETE")
        if missing_shares_provenance:
            reasons.append("SHARES_PROVENANCE_INCOMPLETE")
        if score is None:
            reasons.append("QUALITY_" + observation["quality"]["reason"])
        elif score < min_quality:
            reasons.append("QUALITY_BELOW_THRESHOLD")
        if streak is not None and max_nonpositive_fcf_streak is not None and streak > max_nonpositive_fcf_streak:
            reasons.append("FCF_NONPOSITIVE_STREAK_ABOVE_THRESHOLD")
        if positive_years is not None and min_positive_fcf_years is not None and positive_years < min_positive_fcf_years:
            reasons.append("FCF_POSITIVE_YEARS_BELOW_THRESHOLD")
        if improvement_years is not None and min_fcf_improvement_years is not None and improvement_years < min_fcf_improvement_years:
            reasons.append("FCF_IMPROVEMENT_YEARS_BELOW_THRESHOLD")
        if decline_streak is not None and max_fcf_decline_streak is not None and decline_streak > max_fcf_decline_streak:
            reasons.append("FCF_DECLINE_STREAK_ABOVE_THRESHOLD")
        if valuation is None:
            reasons.extend(observation["dcf_blockers"])
        elif margin is None:
            reasons.append("NONPOSITIVE_INTRINSIC_VALUE")
        elif margin < min_margin:
            reasons.append("MARGIN_BELOW_THRESHOLD")
        if max_terminal_share is not None and valuation is not None:
            if terminal_share is None:
                reasons.append("TERMINAL_SHARE_UNAVAILABLE")
            elif terminal_share > max_terminal_share:
                reasons.append("TERMINAL_SHARE_ABOVE_THRESHOLD")
        observation["screen_reasons"] = reasons
        if forward_days is not None:
            target = days[index] + forward_days
            endpoint = bisect_left(days, target, lo=index + 1)
            if endpoint < len(days) and days[endpoint] - target <= max_forward_delay_days:
                forward_return = _split_return(observation["price_usd"], observations[endpoint]["price_usd"],
                                               return_splits, date.fromordinal(days[index]),
                                               date.fromordinal(days[endpoint]))
                if not isfinite(forward_return):
                    raise ValueError("non-finite forward price return")
                observation["forward_return"] = forward_return
                observation["forward_date"] = observations[endpoint]["date"]
            else:
                observation["forward_return"] = None
                observation["forward_date"] = None
            interval_return = observation["forward_return"]
        else:
            interval_return = observation["next_price_return"]
        if annualized_returns:
            diagnostic = {"holding_days": None, "annualized_price_return": None,
                          "status": "NO_ENDPOINT"}
            if interval_return is not None:
                endpoint_index = endpoint if forward_days is not None else index + 1
                holding_days = days[endpoint_index] - days[index]
                diagnostic["holding_days"] = holding_days
                try:
                    value = expm1((log(observations[endpoint_index]["price_usd"])
                                   - log(observation["price_usd"])
                                   + log(_split_factor(return_splits, date.fromordinal(days[index]),
                                                       date.fromordinal(days[endpoint_index])))) * 365 / holding_days)
                    if not isfinite(value):
                        raise OverflowError
                except OverflowError:
                    diagnostic["status"] = "OUT_OF_RANGE"
                    if selected is not None:
                        annualized_out_of_range[selected] += 1
                else:
                    diagnostic.update(annualized_price_return=value, status="AVAILABLE")
                    if selected is not None:
                        annualized[selected].append(value)
            observation["annualized_return"] = diagnostic
        if observed_drawdown:
            drawdown = None
            if interval_return is not None:
                endpoint_index = endpoint if forward_days is not None else index + 1
                peak = observation["price_usd"]
                drawdown = 0.0
                for point in observations[index + 1:endpoint_index + 1]:
                    price = point["price_usd"] * _split_factor(
                        return_splits, date.fromordinal(days[index]), date.fromisoformat(point["date"]))
                    if not isfinite(price):
                        raise ValueError("split-adjusted drawdown out of range")
                    peak = max(peak, price)
                    drawdown = min(drawdown, price / peak - 1)
                if selected is not None:
                    drawdowns[selected].append(drawdown)
            observation["observed_max_drawdown"] = drawdown
        if distributions is not None:
            end_date = (observation["forward_date"] if forward_days is not None else
                        observations[index + 1]["date"] if index + 1 < len(observations) else None)
            total_return = None
            cash = None
            if end_date is not None:
                start_day = date.fromisoformat(observation["date"])
                end_day = date.fromisoformat(end_date)
                cash = sum(amount * _split_factor(return_splits, start_day, day)
                           for day, amount in distributions if start_day < day <= end_day)
                total_return = interval_return + cash / observation["price_usd"]
                if not isfinite(cash) or not isfinite(total_return):
                    raise ValueError("distribution return out of range")
                if selected is True:
                    selected_total_returns.append(total_return)
                elif selected is False:
                    rejected_total_returns.append(total_return)
            observation["cash_distribution_return"] = {"cash_per_share_usd": cash,
                                                         "total_return": total_return}
        if one_way_cost_bps is not None:
            adjusted = None
            if interval_return is not None:
                cost = one_way_cost_bps / 10000
                # Entry cost is paid in addition to the purchase price; exit
                # cost is charged on sale proceeds. Cash distributions, when
                # supplied, are received without a sale charge.
                cash_yield = (cash / observation["price_usd"]
                              if distributions is not None else 0)
                adjusted = ((1 + interval_return) * (1 - cost) + cash_yield) / (1 + cost) - 1
                if not isfinite(adjusted):
                    raise ValueError("cost-adjusted return out of range")
                if selected is True:
                    cost_selected.append(adjusted)
                elif selected is False:
                    cost_rejected.append(adjusted)
            observation["cost_adjusted_return"] = adjusted
        if benchmark is not None:
            endpoint_date = (observation["forward_date"] if forward_days is not None else
                             observations[index + 1]["date"] if index + 1 < len(observations) else None)
            benchmark_return = None
            excess_return = None
            if (endpoint_date is not None and observation["date"] in benchmark
                    and endpoint_date in benchmark):
                benchmark_return = benchmark[endpoint_date] / benchmark[observation["date"]] - 1
                excess_return = interval_return - benchmark_return
                if not isfinite(benchmark_return) or not isfinite(excess_return):
                    raise ValueError("benchmark return out of range")
            observation["benchmark_return"] = benchmark_return
            observation["excess_return"] = excess_return
            if selected and interval_return is not None:
                if benchmark_return is None:
                    unmatched_benchmark += 1
                else:
                    matched_returns.append((interval_return, benchmark_return, excess_return))
        if selected is False:
            if interval_return is None:
                rejected_without_return += 1
            else:
                rejected_returns.append(interval_return)
                if benchmark is not None:
                    if benchmark_return is None:
                        rejected_unmatched += 1
                    else:
                        rejected_matched.append((interval_return, benchmark_return, excess_return))
        if selected and interval_return is not None:
            eligible_returns.append(interval_return)
            # Greedily keep the earliest selected interval whose start is at
            # or after the previous endpoint. This is descriptive, not a portfolio.
            endpoint_index = endpoint if forward_days is not None else index + 1
            if last_endpoint is None or index >= last_endpoint:
                non_overlapping_returns.append(interval_return)
                last_endpoint = endpoint_index
                if benchmark is not None and benchmark_return is not None:
                    non_overlapping_matched.append((interval_return, benchmark_return, excess_return))
            else:
                non_overlapping_skipped += 1
        elif selected:
            selected_without_return += 1
    # Divide before summing to avoid overflow for finite individual returns.
    average = sum(value / len(eligible_returns) for value in eligible_returns) if eligible_returns else None
    if average is not None and not isfinite(average):
        raise ValueError("average return out of range")
    result["screen"] = {"min_quality": min_quality, "min_margin": min_margin,
                        "selected_intervals": len(eligible_returns),
                        "mean_next_price_return": average if forward_days is None else None,
                        "return_distribution": _return_distribution(eligible_returns)}
    if require_filing_provenance:
        result["screen"]["require_filing_provenance"] = True
    if max_terminal_share is not None:
        result["screen"]["max_terminal_share"] = max_terminal_share
    if max_nonpositive_fcf_streak is not None:
        result["screen"]["max_nonpositive_fcf_streak"] = max_nonpositive_fcf_streak
    if min_positive_fcf_years is not None:
        result["screen"]["min_positive_fcf_years"] = min_positive_fcf_years
    if min_fcf_improvement_years is not None:
        result["screen"]["min_fcf_improvement_years"] = min_fcf_improvement_years
    if max_fcf_decline_streak is not None:
        result["screen"]["max_fcf_decline_streak"] = max_fcf_decline_streak
    result["screen"]["coverage"] = {
        "observations": len(observations),
        "selected": sum(row["screen_selected"] is True for row in observations),
        "rejected": sum(row["screen_selected"] is False for row in observations),
        "undecidable": sum(row["screen_selected"] is None for row in observations),
        "selected_without_return": selected_without_return,
    }
    if observed_drawdown:
        result["screen"]["observed_drawdown"] = {
            name: {"intervals": len(drawdowns[decision]),
                   "distribution": _return_distribution(drawdowns[decision])}
            for name, decision in (("selected", True), ("rejected", False))}
    if annualized_returns:
        result["screen"]["annualized_returns"] = {
            name: {"intervals": len(annualized[decision]),
                   "out_of_range": annualized_out_of_range[decision],
                   "return_distribution": _return_distribution(annualized[decision])}
            for name, decision in (("selected", True), ("rejected", False))}
    # Group by decision date, not endpoint: a forward return may cross years.
    # Keep unavailable outcomes visible instead of treating them as zero.
    cohorts = {}
    for observation in observations:
        year = observation["date"][:4]
        cohort = cohorts.setdefault(year, {"selected": [], "rejected": [],
                                           "undecidable": 0})
        decision = observation["screen_selected"]
        if decision is None:
            cohort["undecidable"] += 1
        else:
            outcome = (observation["forward_return"] if forward_days is not None
                       else observation["next_price_return"])
            cohort["selected" if decision else "rejected"].append(outcome)
    def cohort_group(outcomes):
        available = [value for value in outcomes if value is not None]
        mean = sum(value / len(available) for value in available) if available else None
        if mean is not None and not isfinite(mean):
            raise ValueError("cohort average return out of range")
        return {"observations": len(outcomes), "without_return": len(outcomes) - len(available),
                "mean_return": mean, "return_distribution": _return_distribution(available)}
    result["screen"]["calendar_year_cohorts"] = [
        {"year": int(year), "selected": cohort_group(group["selected"]),
         "rejected": cohort_group(group["rejected"]), "undecidable": group["undecidable"]}
        for year, group in cohorts.items()]
    reason_counts = {}
    for observation in observations:
        for reason in observation["screen_reasons"]:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
    result["screen"]["reason_counts"] = reason_counts
    rejected_count = len(rejected_returns)
    rejected_mean = (sum(value / rejected_count for value in rejected_returns)
                     if rejected_count else None)
    if rejected_mean is not None and not isfinite(rejected_mean):
        raise ValueError("rejected average return out of range")
    result["screen"]["rejected"] = {
        "intervals": rejected_count,
        "without_return": rejected_without_return,
        "mean_return": rejected_mean,
        "return_distribution": _return_distribution(rejected_returns),
    }
    if benchmark is not None:
        count = len(rejected_matched)
        means = [sum(row[i] / count for row in rejected_matched) if count else None
                 for i in range(3)]
        if any(value is not None and not isfinite(value) for value in means):
            raise ValueError("rejected benchmark average out of range")
        result["screen"]["rejected"]["benchmark"] = {
            "matched_intervals": count,
            "intervals_without_benchmark": rejected_unmatched,
            "mean_asset_return": means[0], "mean_benchmark_return": means[1],
            "mean_excess_return": means[2],
            **_paired_benchmark_distributions(rejected_matched),
        }
    count_non_overlapping = len(non_overlapping_returns)
    non_overlapping_mean = (sum(value / count_non_overlapping for value in non_overlapping_returns)
                            if count_non_overlapping else None)
    if non_overlapping_mean is not None and not isfinite(non_overlapping_mean):
        raise ValueError("non-overlapping average return out of range")
    result["screen"]["non_overlapping"] = {
        "selected_intervals": count_non_overlapping,
        "skipped_overlapping_intervals": non_overlapping_skipped,
        "mean_return": non_overlapping_mean,
        "return_distribution": _return_distribution(non_overlapping_returns),
    }
    if benchmark is not None:
        matched_count = len(non_overlapping_matched)
        means = [sum(row[i] / matched_count for row in non_overlapping_matched) if matched_count else None
                 for i in range(3)]
        if any(value is not None and not isfinite(value) for value in means):
            raise ValueError("non-overlapping benchmark average out of range")
        result["screen"]["non_overlapping"]["benchmark"] = {
            "matched_selected_intervals": matched_count,
            "selected_intervals_without_benchmark": count_non_overlapping - matched_count,
            "mean_asset_return": means[0], "mean_benchmark_return": means[1],
            "mean_excess_return": means[2],
            **_paired_benchmark_distributions(non_overlapping_matched),
        }
    if forward_days is not None:
        result["screen"].update(forward_days=forward_days,
                                max_forward_delay_days=max_forward_delay_days,
                                mean_forward_return=average,
                                selected_without_forward_return=selected_without_return)
    if benchmark is not None:
        count = len(matched_returns)
        means = [sum(row[i] / count for row in matched_returns) if count else None
                 for i in range(3)]
        if any(value is not None and not isfinite(value) for value in means):
            raise ValueError("benchmark average out of range")
        result["screen"]["benchmark"] = {
            "matched_selected_intervals": count,
            "selected_intervals_without_benchmark": unmatched_benchmark,
            "mean_asset_return": means[0], "mean_benchmark_return": means[1],
            "mean_excess_return": means[2],
            **_paired_benchmark_distributions(matched_returns),
        }
    if distributions is not None:
        def distribution_summary(values):
            mean = sum(value / len(values) for value in values) if values else None
            if mean is not None and not isfinite(mean):
                raise ValueError("distribution average out of range")
            return {"intervals": len(values), "mean_total_return": mean,
                    "return_distribution": _return_distribution(values)}
        result["screen"]["cash_distribution_returns"] = {
            "selected": distribution_summary(selected_total_returns),
            "rejected": distribution_summary(rejected_total_returns),
        }
    if one_way_cost_bps is not None:
        def cost_summary(values):
            mean = sum(value / len(values) for value in values) if values else None
            if mean is not None and not isfinite(mean):
                raise ValueError("cost-adjusted average out of range")
            return {"intervals": len(values), "mean_return": mean,
                    "return_distribution": _return_distribution(values)}
        result["screen"]["cost_sensitivity"] = {
            "one_way_cost_bps": one_way_cost_bps,
            "includes_cash_distributions": distributions is not None,
            "selected": cost_summary(cost_selected),
            "rejected": cost_summary(cost_rejected),
        }
    if dcf_scenarios is not None:
        summaries = []
        for scenario_index, spec in enumerate(dcf_scenarios):
            decisions = []
            returns = []
            without_return = 0
            for observation in observations:
                scenario = observation["dcf_scenarios"][scenario_index]
                score = observation["quality"]["score"]
                value = scenario["dcf"]
                margin = value["margin_of_safety"] if value else None
                terminal_share = value["terminal_share_of_enterprise_value"] if value else None
                streak = observation["quality"].get("resilience", {}).get("longest_nonpositive_streak")
                positive_years = observation["quality"].get("positive_fcf_years")
                improvement_years = observation["quality"].get("resilience", {}).get("fcf_improvement_years")
                decline_streak = observation["quality"].get("resilience", {}).get("longest_fcf_decline_streak")
                provenance_blocked = any(reason in observation["screen_reasons"] for reason in
                                         ("FCF_PROVENANCE_INCOMPLETE", "SHARES_PROVENANCE_INCOMPLETE"))
                selected = (None if score is None or margin is None or provenance_blocked
                            or (max_terminal_share is not None and terminal_share is None) else
                            score >= min_quality and margin >= min_margin and
                            (max_terminal_share is None or terminal_share <= max_terminal_share) and
                            (max_nonpositive_fcf_streak is None or streak <= max_nonpositive_fcf_streak) and
                            (min_positive_fcf_years is None or positive_years >= min_positive_fcf_years) and
                            (min_fcf_improvement_years is None or improvement_years >= min_fcf_improvement_years) and
                            (max_fcf_decline_streak is None or decline_streak <= max_fcf_decline_streak))
                scenario["screen_selected"] = selected
                decisions.append(selected)
                interval = (observation["forward_return"] if forward_days is not None
                            else observation["next_price_return"])
                if selected is True:
                    if interval is None:
                        without_return += 1
                    else:
                        returns.append(interval)
            mean = sum(value / len(returns) for value in returns) if returns else None
            if mean is not None and not isfinite(mean):
                raise ValueError("scenario average return out of range")
            summaries.append({"name": spec["name"],
                              "selected": decisions.count(True),
                              "rejected": decisions.count(False),
                              "undecidable": sum(x is None for x in decisions),
                              "selected_intervals": len(returns),
                              "selected_without_return": without_return,
                              "mean_return": mean,
                              "return_distribution": _return_distribution(returns)})
        result["scenario_screens"] = summaries
    return result
