"""Publish a separate, immutable research supplement. Never import into PIT windows."""
import argparse
from datetime import date, datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from .debt_batch import Batch, LOT
from .issuer_diagnostics import _check, _load
from .valuation import MIN_MARGIN_OF_SAFETY

STUDY = "424aa5db2ded0421538b989105523356bd96f46a6163886f3d7ad93064d01a1e"
INDEX = "72500451ddf9842e593491c1d92e6003096d8826653ae626747f5e13f139b9dd"
SESSION = "2026-12-11"
ADDITIONS = {"IBM", "CINF", "GD", "IEX", "WSM"} | set(LOT)
NEAR = {"MGM", "INTU"}


def availability(times, now):
    parsed = [datetime.fromisoformat(t) for t in times]
    _check(all(t.utcoffset() is not None and t <= now for t in parsed))
    return max(parsed).astimezone(timezone.utc).isoformat()


def scenarios(results, price):
    _check(set(results) == {"central", "pessimistic", "optimistic"})
    return {key: dict(**value, margin_price_usd=value["intrinsic_per_share"] *
                      (1 - MIN_MARGIN_OF_SAFETY),
                      price_gap_usd=value["intrinsic_per_share"] *
                      (1 - MIN_MARGIN_OF_SAFETY) - price)
            for key, value in results.items()}


def validate_lot_row(row, issuer):
    fcf, shares, quote = row["fcf"], row["shares"], row["quote"]
    _check(quote["currency"] == "USD" and not quote["split_quarantine"] and quote["close"] > 0)
    _check(fcf["provenance_complete"] and shares["provenance_complete"] and shares["value"] > 0)
    _check(fcf["operating_cash_flow_usd"] - fcf["capex_usd"] == fcf["free_cash_flow_usd"])
    _check(len(shares["accessions"]) == 1)
    for accession, filed, end in (
            (fcf["accession"], fcf["operating_filed"], fcf["period_end"]),
            (fcf["accession"], fcf["capex_filed"], fcf["period_end"]),
            (shares["accessions"][0], shares["filed"], shares["end"])):
        filing = issuer["timeline"][accession]
        _check(end <= filed == filing["day"] < SESSION)
        accepted = datetime.fromisoformat(filing["accepted"])
        _check(accepted.utcoffset() is not None and accepted.date().isoformat() < SESSION
               and accepted <= datetime.fromisoformat(issuer["facts"]["observed_at"]))


def build(archive, fund, statements, facts):
    rows = _load(archive, STUDY, "ACCEPTANCE_ONLY", SESSION)
    index = (fund / "index.json").read_bytes()
    _check(sha256(index).hexdigest() == INDEX)
    chunks = json.loads(index)["chunks"]
    batch = Batch(statements, facts, prospective=True)
    items = {}
    for original in rows.values():
        symbol = original["symbols"][0]
        if symbol not in ADDITIONS | NEAR:
            continue
        _check(symbol not in items and bool(original["scenarios"]) == (symbol in NEAR))
        key, digest = chunks[str(original["cik"])]
        raw = gzip.decompress((fund / "private" / (key + ".gz")).read_bytes())
        _check(sha256(raw).hexdigest() == digest)
        issuer = json.loads(raw)
        if symbol in LOT:
            validate_lot_row(original, issuer)
        row = dict(original, scenarios={})
        _check(batch.apply(issuer, row, date.fromisoformat(SESSION)) == "RECONCILED")
        if symbol in NEAR:
            _check(row["scenarios"] == original["scenarios"]
                   and row["debt_review"] == original["debt_review"])
        quote = row["quote"]
        review = row["debt_review"]
        source = review["source"]
        _check(quote["date"] == SESSION and quote["symbol"] == symbol)
        times = [quote["observed"], row["observed"], source["accepted"],
                 source["observed"], issuer["facts"]["observed_at"],
                 review["evidence"]["local_available"]]
        items[symbol] = dict(kind="ADDITION" if symbol in ADDITIONS else "SENSITIVITY",
                             inputs_available_at=availability(times, datetime.now(timezone.utc)),
                             quote=quote, review=review, companyfacts_sha256=row["companyfacts_sha256"],
                             facts_received_at=issuer["facts"]["observed_at"],
                             fcf=row["fcf"], shares=row["shares"],
                             scenarios=scenarios(row["scenarios"], quote["close"]))
    _check(set(items) == ADDITIONS | NEAR)
    return dict(schema=1, study_sha256=STUDY, index_sha256=INDEX, session=SESSION,
                paper_eligible=False, point_in_time=False, signal_generated=False,
                margin_required=MIN_MARGIN_OF_SAFETY, issuers=items)


def publish(report, directory):
    data = json.dumps(report, sort_keys=True, allow_nan=False).encode()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (sha256(data).hexdigest() + ".json")
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            target.hardlink_to(tmp.name)
        except FileExistsError:
            _check(not target.is_symlink() and target.read_bytes() == data)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "fund", "statements", "facts", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    supplement = build(args.archive, args.fund, args.statements, args.facts)
    artifact = publish(supplement, args.output)
    print(publish(dict(artifact=artifact.name, published_at=datetime.now(timezone.utc).isoformat(),
                       paper_eligible=False, point_in_time=False), args.output))
