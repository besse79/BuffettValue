"""Private research triage between two coverage runs on identical input data."""
from collections import Counter
import json
from hashlib import sha256
from pathlib import Path
import sys


def qualification(before, after):
    def index(study):
        rows = {r["cik"]: r for r in study["issuers"]}
        if (study["policy"] != "ACCEPTANCE_ONLY" or study["signal_generated"] is not False
                or study["paper_eligible"] is not False or len(rows) != len(study["issuers"])
                or any(r["paper_eligible"] is not False for r in rows.values())):
            raise ValueError("invalid study")
        return rows

    old, new = index(before), index(after)
    if old.keys() != new.keys() or any(before[k] != after[k] for k in ("session", "years", "scenarios")):
        raise ValueError("incomparable studies")
    tasks = []
    for cik, prev in old.items():
        row = new[cik]
        if any(prev.get(k) != row.get(k) for k in
               ("quote", "symbols", "companyfacts_sha256", "quality", "fcf", "shares", "blockers")):
            raise ValueError("issuer drift")
        if (prev["scenarios"] or not prev.get("quote") or len(prev["blockers"]) != 1
                or (prev.get("quality") or 0) < 4):
            continue
        reason, = prev["blockers"]
        record = dict(cik=cik, symbols=row["symbols"], score=row["quality"], blocker=reason,
                      facts=row["companyfacts_sha256"], paper_eligible=False)
        if row["scenarios"]:
            proof = row["debt_review"]
            if (not reason.startswith("DEBT_") or proof["source"]["cik"] != cik
                    or proof["evidence"]["accession"] != proof["source"]["accession"]
                    or row["debt_batch"]["status"] != "RECONCILED"
                    or proof["evidence"]["paper_eligible"] is not False):
                raise ValueError("unverified reconciliation")
            record.update(action="RESEARCH_DCF", accession=proof["source"]["accession"],
                          downside=row["scenarios"]["pessimistic"]["margin_of_safety"])
        elif reason.startswith("DEBT_"):
            record["action"] = ("OBTAIN_PRIMARY_FILING" if row.get("debt_batch", {}).get("status")
                                == "NO_PRIMARY_REVIEW" else "RECONCILE_DEBT_TABLE")
        else:
            record["action"] = "CHECK_" + reason
        tasks.append(record)
    return dict(session=before["session"], actions=dict(Counter(x["action"] for x in tasks)),
                tasks=sorted(tasks, key=lambda x: (-x["score"], x["cik"])), paper_eligible=False)


if __name__ == "__main__":
    left, right = (Path(arg).read_bytes() for arg in sys.argv[1:])
    result = qualification(json.loads(left), json.loads(right))
    result["sources"] = [sha256(raw).hexdigest() for raw in (left, right)]
    print(json.dumps(result, sort_keys=True, allow_nan=False))
