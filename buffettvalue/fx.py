"""Read-only ECB conversion for EUR-denominated research valuations."""
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from urllib.request import urlopen
from urllib.parse import urlencode
import json

def to_eur(amount, currency, day, as_of, base_url="http://127.0.0.1:8100"):
    amount = Decimal(str(amount))
    if not amount.is_finite() or amount < 0 or currency not in ("EUR", "USD"):
        raise ValueError("invalid amount or currency")
    if as_of.utcoffset() is None or as_of > datetime.now(timezone.utc) or day > as_of.date():
        raise ValueError("invalid cutoff")
    if currency == "EUR":
        return amount
    for age in range(5):
        effective = day - timedelta(days=age)
        url = base_url.rstrip("/") + "/v1/fx?" + urlencode(dict(base="EUR",quote="USD",date=effective.isoformat(),as_of=as_of.isoformat()))
        from urllib.error import HTTPError
        try:
            with urlopen(url, timeout=6) as response:
                row = json.load(response)
        except HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        rate = Decimal(str(row["rate"]))
        published = datetime.fromisoformat(row["published_at"].replace("Z","+00:00"))
        available = datetime.fromisoformat(row["first_available_at"].replace("Z","+00:00"))
        if row["base"]!="EUR" or row["quote"]!="USD" or row["provider"]!="ecb" or row["effective_date"]!=effective.isoformat() or not rate.is_finite() or rate<=0 or not published<=available<=as_of:
            raise ValueError("invalid FX provenance")
        return amount/rate
    raise ValueError("missing fresh ECB FX")


def observed_rate(day, as_of, base_url="http://127.0.0.1:8100"):
    """Return a cutoff-valid ECB EUR/USD row with both raw and inverse rates."""
    from urllib.error import HTTPError

    if type(day) is not date or not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("invalid FX cutoff")
    if day > as_of.date() or as_of > datetime.now(timezone.utc):
        raise ValueError("invalid FX cutoff")
    for age in range(5):
        effective = day - timedelta(days=age)
        url = base_url.rstrip("/") + "/v1/fx?" + urlencode(
            dict(base="EUR", quote="USD", date=effective.isoformat(), as_of=as_of.isoformat()))
        try:
            with urlopen(url, timeout=6) as response:
                row = json.load(response)
        except HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        try:
            rate = Decimal(str(row["rate"]))
            published = datetime.fromisoformat(row["published_at"].replace("Z", "+00:00"))
            available = datetime.fromisoformat(row["first_available_at"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError("invalid ECB FX provenance") from exc
        if (row.get("base") != "EUR" or row.get("quote") != "USD"
                or row.get("provider") != "ecb"
                or row.get("effective_date") != effective.isoformat()
                or not rate.is_finite() or rate <= 0
                or published.tzinfo is None or available.tzinfo is None
                or published > available or available > as_of):
            raise ValueError("invalid ECB FX provenance")
        return {
            "fx_source": "ECB", "fx_base": "EUR", "fx_quote": "USD",
            "fx_date": effective.isoformat(), "fx_rate": str(rate),
            "eur_per_unit": str(Decimal(1) / rate),
            "fx_published_at": published.isoformat(),
            "fx_observed_at": available.isoformat(),
        }
    raise ValueError("missing fresh ECB FX")
