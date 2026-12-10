"""Fail-closed SEC ticker to current MKD listing resolution."""
import json
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import UUID

SEC_EXCHANGE_MIC = {
    "Nasdaq": "XNAS",
    "NYSE": "XNYS",
    "NYSE American": "XASE",
    "NYSE Arca": "ARCX",
    "Cboe BZX": "BATS",
    "Cboe BYX": "BATY",
    "Cboe EDGA": "EDGA",
    "Cboe EDGX": "EDGX",
    "Investors Exchange": "IEXG",
}


def resolve_sec_ticker(directory, ticker):
    if not isinstance(ticker, str) or not ticker.strip():
        raise ValueError("Ticker is required")
    symbol = ticker.strip().upper()
    if len(symbol) > 24 or any(not (c.isalnum() or c in ".-^") for c in symbol):
        raise ValueError("Ticker format is invalid")
    matches = [row for row in directory if row.get("ticker") == symbol]
    if not matches:
        raise LookupError("SEC_TICKER_NOT_FOUND")
    if len(matches) != 1:
        raise LookupError("SEC_TICKER_AMBIGUOUS")
    row = matches[0]
    mic = SEC_EXCHANGE_MIC.get(row.get("exchange"))
    if mic is None:
        raise LookupError("SEC_EXCHANGE_MIC_UNSUPPORTED")
    return {"ticker": symbol, "cik": row["cik"], "sec_name": row["name"],
            "exchange": row["exchange"], "mic": mic}


def fetch_mkd_identity(*, base_url, symbol, mic, as_of, opener=urlopen):
    if not isinstance(base_url, str):
        raise ValueError("MKD_API_URL is not configured")
    parsed = urlsplit(base_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment
            or (parsed.scheme == "http" and parsed.hostname not in
                ("localhost", "127.0.0.1", "host.docker.internal", "market-data-hub", "mkd"))):
        raise ValueError("MKD_API_URL must be an internal API origin")
    if not isinstance(as_of, str) or not as_of.endswith("Z"):
        raise ValueError("A UTC as_of timestamp is required")
    query = urlencode({"symbol": symbol, "mic": mic, "as_of": as_of})
    req = Request(base_url.rstrip("/") + "/v1/instruments?" + query,
                  headers={"Accept": "application/json"})
    with opener(req, timeout=10) as response:
        payload = response.read(100_001)
    if len(payload) > 100_000:
        raise ValueError("MKD identity response exceeds size limit")
    document = json.loads(payload)
    if not isinstance(document, dict):
        raise ValueError("MKD identity response invalid")
    try:
        instrument_id = str(UUID(document["instrument_id"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("MKD instrument UUID invalid") from exc
    if (document.get("symbol") != symbol or document.get("mic") != mic
            or document.get("currency") not in ("EUR", "USD")
            or not isinstance(document.get("name"), str) or not document["name"].strip()):
        raise ValueError("MKD ticker, MIC, name, or currency mismatch")
    return {"instrument_id": instrument_id, "mkd_name": document["name"].strip(),
            "currency": document["currency"], "symbol": symbol, "mic": mic}


def resolve_identity(*, ticker, sec_user_agent, mkd_base_url, as_of,
                     ticker_fetcher, identity_fetcher=fetch_mkd_identity):
    """Resolve one unique SEC listing to one exact active MKD listing."""
    from .sec_download import fetch_ticker_directory
    try:
        directory = ticker_fetcher(sec_user_agent) if ticker_fetcher else fetch_ticker_directory(sec_user_agent)
    except (OSError, ValueError, TypeError) as exc:
        raise OSError("SEC ticker directory unavailable or invalid") from exc
    sec = resolve_sec_ticker(directory, ticker)
    try:
        mkd = identity_fetcher(base_url=mkd_base_url, symbol=sec["ticker"],
                               mic=sec["mic"], as_of=as_of)
    except (OSError, ValueError, TypeError) as exc:
        raise OSError("MKD identity unavailable or invalid") from exc
    if mkd["symbol"] != sec["ticker"] or mkd["mic"] != sec["mic"]:
        raise ValueError("SEC and MKD listing mismatch")
    clean_name = lambda value: re.sub(r"[^a-z0-9]+", "", value.casefold())
    if clean_name(sec["sec_name"]) != clean_name(mkd["mkd_name"]):
        raise LookupError("SEC_MKD_ISSUER_NAME_MISMATCH")
    return {**sec, **mkd, "as_of": as_of,
            "identity_source": "SEC_COMPANY_TICKERS_EXCHANGE+MKD",
            "paper_eligible": False, "live_execution_authorized": False}
