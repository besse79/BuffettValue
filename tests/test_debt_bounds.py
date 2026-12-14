from datetime import date
from decimal import Decimal as D
from hashlib import sha256
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from buffettvalue.debt_bounds import (_bounds, _instant_values, _document, diagnose,
                                     CASH, CURRENT, NONCURRENT, EQUITY, TOTAL)
from buffettvalue.sec import summarize
from test_sec_market_api import sec_document


class DebtBoundsTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.doc = sec_document()
        gaap = self.doc["facts"]["us-gaap"]
        template = gaap[CURRENT]["units"]["USD"][0]
        self.values = {CURRENT: 100, NONCURRENT: 500, TOTAL: 600, CASH: 200,
                       "Assets": 1500, "LiabilitiesAndStockholdersEquity": 1500,
                       "Liabilities": 1000, "LiabilitiesCurrent": 400,
                       "LiabilitiesNoncurrent": 600, EQUITY: 500,
                       "CommercialPaper": 40, "ShortTermBorrowings": 40}
        for tag, amount in self.values.items():
            gaap[tag] = {"units": {"USD": [dict(template, val=amount)]}}
        self.end = date(2024, 12, 31)
        self.session = date(2025, 2, 4)
        self.issuer = dict(cik=320193, observed="2025-02-05T00:00:00Z",
                           timeline={template["accn"]: dict(day="2025-02-01", form="10-K",
                                                            accepted="2025-02-01T22:00:00Z")})
        payload = json.dumps(self.doc).encode()
        digest = sha256(payload).hexdigest()
        self.issuer["facts"] = dict(cik="0000320193", sha256=digest, observed_at="2025-02-04T22:00:00Z",
                                    url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json")
        self.path = self.directory / "2025-02-04" / (digest + ".gz")
        self.path.parent.mkdir()
        self.path.write_bytes(gzip.compress(payload))
        facts = summarize(self.doc, "2025-02-03")
        self.row = dict(cik=320193, companyfacts_sha256=digest, scenarios={},
                        blockers=["DEBT_UNMODELED_DEBT_COMPONENT"],
                        debt=dict(period_end=str(self.end), component="ShortTermBorrowings"),
                        fcf=facts["annual_fcf"][-1], shares=facts["shares"],
                        quote=dict(cik=320193, currency="USD", close=500, date=str(self.session)))

    def evaluate(self, study=True):
        return diagnose(self.directory, self.issuer, self.row, self.session, acceptance_only=study)

    def test_components_and_totals_never_added_twice(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "BOUNDED_RESEARCH_ONLY")
        self.assertEqual(result["gross_debt_floor_usd"], "600")
        self.assertEqual(result["gross_debt_ceiling_usd"], "1000")
        self.assertEqual(result["net_debt_floor_usd"], "400")
        self.assertEqual(result["net_debt_ceiling_usd"], "800")
        self.assertFalse(result["paper_eligible"])
        self.assertFalse(result["point_valuation"])
        self.assertEqual(self.row["scenarios"], {})
        self.assertEqual(set(result["sensitivity"]), {"pessimistic", "central", "optimistic"})
        for value in result["sensitivity"].values():
            self.assertAlmostEqual(value["intrinsic_ceiling_usd"] - value["intrinsic_floor_usd"], 8)
            self.assertTrue(value["below_required_margin_even_at_ceiling"])

    def test_disjoint_liabilities_or_explicit_total_only(self):
        values = {k: D(v) for k, v in self.values.items()}
        del values["Liabilities"]
        self.assertEqual(_bounds(values), (400, 800))
        values[CASH] = D(1050)
        self.assertEqual(_bounds(values), (-450, -50))
        del values["LiabilitiesNoncurrent"]
        with self.assertRaisesRegex(ValueError, "MISSING_LIABILITY_TOTAL"):
            _bounds(values)

    def test_conflicts_and_unrelated_issues_do_not_yield_intervals(self):
        self.assertEqual(self.evaluate(False)["reason"], "RESEARCH_ONLY")
        self.row["blockers"].append("SHARES_STALE")
        self.assertEqual(self.evaluate()["reason"], "OTHER_BLOCKERS")
        self.row["blockers"] = ["DEBT_AGGREGATE_MISMATCH"]
        self.assertEqual(self.evaluate()["reason"], "CONFLICTING_AGGREGATE")
        self.row["scenarios"] = {"central": {}}
        self.assertEqual(self.evaluate()["reason"], "ALREADY_REVIEWED")

    def test_balance_must_tie_out_and_aggregates_must_agree(self):
        for key in ("Liabilities", "LiabilitiesNoncurrent", "Assets", EQUITY, TOTAL):
            values = {k: D(v) for k, v in self.values.items()}
            values[key] += 1
            with self.assertRaises(ValueError):
                _bounds(values)
        with self.assertRaisesRegex(ValueError, "MATURITY_SCOPE_MISMATCH"):
            _bounds(dict(self.values, ShortTermBorrowings=401))

    def test_mixed_filings_units_and_duplicate_values_fail_closed(self):
        entries = self.doc["facts"]["us-gaap"]["Assets"]["units"]
        record = entries["USD"][0]
        for extra in (dict(record, accn="0000000000-25-000001"), dict(record, val=10),
                      dict(record, start="2024-01-01"), dict(record, end="2025-01-01")):
            entries["USD"].append(extra)
            with self.assertRaises(ValueError):
                _instant_values(self.doc, self.issuer, self.end, self.session)
            entries["USD"].pop()
        entries["EUR"] = [record]
        with self.assertRaisesRegex(ValueError, "INVALID_UNIT"):
            _instant_values(self.doc, self.issuer, self.end, self.session)

    def test_timing_and_digest(self):
        self.assertEqual(_document(self.directory, self.issuer), self.doc)
        filing = next(iter(self.issuer["timeline"].values()))
        filing["accepted"] = "2025-02-04T00:00:00Z"
        self.assertEqual(self.evaluate()["status"], "EXCLUDED")
        self.path.write_bytes(gzip.compress(b"{}"))
        with self.assertRaisesRegex(ValueError, "DOCUMENT_MISMATCH"):
            self.evaluate()

    def test_raw_input_reconciliation(self):
        self.row["fcf"]["free_cash_flow_usd"] += 1
        self.assertEqual(self.evaluate()["reason"], "RAW_FCF_OR_SHARES_MISMATCH")

    def test_identity_url_and_observation_must_match_archive(self):
        meta = self.issuer["facts"]
        for key, bad in (("cik", "320194"), ("url", "https://example.invalid"),
                         ("observed_at", "2025-02-06T00:00:00Z")):
            original = meta[key]
            meta[key] = bad
            with self.assertRaises(ValueError):
                self.evaluate()
            meta[key] = original

    def test_short_term_total_cannot_contradict_its_components(self):
        with self.assertRaisesRegex(ValueError, "CURRENT_AGGREGATE_MISMATCH"):
            _bounds(dict(self.values, DebtCurrent=120, CommercialPaper=130))
