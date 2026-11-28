"""Read-only ECB conversion for EUR-denominated research valuations."""
from datetime import datetime, timezone, timedelta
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
