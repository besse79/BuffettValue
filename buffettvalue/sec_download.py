"""SEC companyfacts download with SEC-compliant identification and local cache."""
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.request import Request, urlopen
from .sec import summarize
from datetime import date

SEC_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"

def validate_user_agent(user_agent):
    """Validate an explicit SEC contact before any request."""
    if not isinstance(user_agent, str):
        raise ValueError("SEC_USER_AGENT must contain an application name and contact email")
    normalized = user_agent.strip()
    if not normalized or "@" not in normalized or len(normalized) < 12:
        raise ValueError("SEC_USER_AGENT must contain an application name and contact email")
    return normalized


def fetch_companyfacts(cik, user_agent, cache_dir, opener=urlopen):
    if not isinstance(cik, int) or isinstance(cik, bool) or not 1 <= cik <= 9999999999:
        raise ValueError("CIK must be an integer between 1 and 9999999999")
    user_agent = validate_user_agent(user_agent)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"CIK{cik:010d}.json"
    req = Request(SEC_URL.format(cik=cik), headers={
        "User-Agent": user_agent.strip(), "Accept": "application/json"})
    with opener(req, timeout=25) as response:
        payload = response.read(20_000_001)
    if len(payload) > 20_000_000:
        raise ValueError("SEC response exceeds size limit")
    document = json.loads(payload)
    if not isinstance(document, dict) or type(document.get("cik")) is not int or document["cik"] != cik:
        raise ValueError("SEC response CIK mismatch")
    if not isinstance(document.get("facts"), dict):
        raise ValueError("SEC response missing facts")
    from tempfile import NamedTemporaryFile
    temporary = None
    try:
        with NamedTemporaryFile(dir=cache_dir, prefix=target.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return document, target


def fetch_ticker_directory(user_agent, opener=urlopen):
    """Fetch the SEC's current ticker/CIK/exchange directory; fail closed on bad shape."""
    user_agent = validate_user_agent(user_agent)
    req = Request(SEC_TICKERS_URL, headers={
        "User-Agent": user_agent, "Accept": "application/json"})
    with opener(req, timeout=25) as response:
        payload = response.read(5_000_001)
    if len(payload) > 5_000_000:
        raise ValueError("SEC ticker directory exceeds size limit")
    document = json.loads(payload)
    if not isinstance(document, dict) or document.get("fields") != ["cik", "name", "ticker", "exchange"]:
        raise ValueError("SEC ticker directory schema mismatch")
    rows = document.get("data")
    if not isinstance(rows, list) or not rows or len(rows) > 100_000:
        raise ValueError("SEC ticker directory data invalid")
    normalized = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 4
                or type(row[0]) is not int or not 1 <= row[0] <= 9_999_999_999
                or not all(isinstance(value, str) and value.strip()
                           for value in row[1:3])
                or (row[3] is not None and
                    (not isinstance(row[3], str) or not row[3].strip()))):
            raise ValueError("SEC ticker directory contains an invalid row")
        normalized.append({"cik": row[0], "name": row[1].strip(),
                           "ticker": row[2].strip().upper(),
                           "exchange": row[3].strip() if isinstance(row[3], str) else None})
    return normalized

def main(argv=None):
    parser = argparse.ArgumentParser(description="Download SEC Company Facts and summarize filed FCF")
    parser.add_argument("--cik", type=int, required=True)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--cache-dir", default="data/sec")
    args = parser.parse_args(argv)
    try:
        as_of = date.fromisoformat(args.as_of)
        if as_of.isoformat() != args.as_of or as_of > date.today():
            raise ValueError("as-of must be a valid ISO date no later than today")
        document, path = fetch_companyfacts(args.cik, os.getenv("SEC_USER_AGENT"), args.cache_dir)
        result = summarize(document, args.as_of)
        result["cache_file"] = str(path)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, TimeoutError) as exc:
        print(f"SEC_DOWNLOAD_ERROR: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
