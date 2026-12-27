from datetime import datetime, timezone
from buffettvalue.prospective import availability, publish, scenarios
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree as ET

from buffettvalue.coverage import report
from buffettvalue.debt_batch import (
    AMOUNT, BANK, CASH, CURRENT, CURRENT_TOTAL, DISCOUNT, GROSS, INCLUSIVE, INSTANCE,
    ISSUE_COSTS, NONCURRENT, PRINCIPAL, SHORT, TOTAL, Batch, _reconcile, _values,
)


class BatchTests(TestCase):
    def test_scoped_presentations_and_exact_adjustments(self):
        for symbol, values in (
                ("COR", {TOTAL: 50, CURRENT_TOTAL: 7, NONCURRENT: 43}),
                ("INTU", {TOTAL: 50, CURRENT: 7, NONCURRENT: 43, PRINCIPAL: 52, DISCOUNT: 2}),
                ("BMY", {SHORT: 7, CURRENT_TOTAL: 7, BANK: 4, CURRENT: 3, NONCURRENT: 43, TOTAL: 46}),
                ("PTC", {GROSS: 50, CURRENT: 7, TOTAL: 43, "ptc:GrossDebt": 52, ISSUE_COSTS: 2}),
                ("TEL", {CURRENT_TOTAL: 7, NONCURRENT: 43, "tel:CurrentAndLongTermDebt": 50,
                         "tel:DebtInstrumentCarryingAmount1": 52, DISCOUNT: 2}),
                ("RCL", {GROSS: 50, CURRENT_TOTAL: 7, INCLUSIVE+"Current": 7, INCLUSIVE: 43,
                         "rcl:DebtLongTermAndShortTermIncludingFinancingCosts": 52, ISSUE_COSTS: 2})):
            with self.subTest(symbol=symbol):
                sample = {k: D(v) for k, v in values.items()}
                sample[CASH] = D(55)
                gross, net, checks = _reconcile(symbol, sample)
                self.assertEqual((gross, net), (50, -5))
                self.assertIn("CARRYING_SPLIT", checks)
                for key in values:
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, dict(sample, **{key: sample[key]+D("0.001")}))
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, {k: v for k, v in sample.items() if k != key})
                with self.assertRaisesRegex(ValueError, "UNEXPLAINED"):
                    _reconcile(symbol, dict(sample, FinanceLeaseLiability=D(4)))

    def test_context_currency_and_conflicting_duplicates(self):
        source = dict(cik=42, report="2026-03-31")
        root = ET.Element("root")
        unit = ET.SubElement(root, INSTANCE+"unit", id="usd")
        ET.SubElement(unit, INSTANCE+"measure").text = "iso4217:USD"
        scope = ET.SubElement(root, INSTANCE+"context", id="scope")
        entity = ET.SubElement(scope, INSTANCE+"entity")
        ET.SubElement(entity, INSTANCE+"identifier").text = "0000000042"
        period = ET.SubElement(scope, INSTANCE+"period")
        ET.SubElement(period, INSTANCE+"instant").text = "2026-03-31"
        for index, value, scale in (("x", "1,200", "3"), ("y", "1.2", "6")):
            fact = ET.SubElement(root, AMOUNT, contextRef="scope", unitRef="usd",
                                 name="us-gaap:"+TOTAL, scale=scale, id=index)
            fact.text = value
        def read():
            return _values(ET.tostring(root), source, {TOTAL})
        self.assertEqual(read(), ({TOTAL: D(1200000)}, "scope", {TOTAL: ["x", "y"]}))
        fact.text = "1.21"
        with self.assertRaisesRegex(ValueError, "AMBIGUOUS"):
            read()
        fact.set("unitRef", "eur")
        with self.assertRaisesRegex(ValueError, "INVALID_AMOUNT"):
            read()
        ET.SubElement(entity, INSTANCE+"segment")
        with self.assertRaisesRegex(ValueError, "CONTEXT"):
            read()

    def test_requires_pinned_manifest_and_explicit_research_mode(self):
        with TemporaryDirectory() as folder:
            p = Path(folder)
            (p/"sources.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "DIGEST"):
                Batch(p, p)
            for acceptance_only, folder in ((False, p), (True, None)):
                with self.assertRaisesRegex(ValueError, "exploratory"):
                    report(p, {}, date(2026, 12, 11), acceptance_only=acceptance_only,
                           debt_batch=p, debt_facts=folder)

    def test_unreviewed_primary_and_no_primary_stay_separate(self):
        batch = object.__new__(Batch)
        batch.sources = {"EX": {"cik": 1}}
        row = dict(symbols=["EX"], blockers=["DEBT_UNRESOLVED"], scenarios={})
        self.assertEqual(batch.apply({}, row, None), "UNRECONCILED_PRESENTATION")
        row["symbols"] = ["UNSEEN"]
        self.assertEqual(batch.apply({}, row, None), "NO_PRIMARY_REVIEW")
        row["blockers"].append("SHARES_MISSING")
        self.assertIsNone(batch.apply({}, row, None))
        self.assertEqual(row["scenarios"], {})

    def test_leases_nested_or_additive_are_never_counted_twice(self):
        from buffettvalue.debt_batch import LEASE, LC, LN
        common = {CASH: D(4), CURRENT: D(5), NONCURRENT: D(15), TOTAL: D(20),
                  LC: D(1), LN: D(3), LEASE: D(4)}
        for symbol, carrying in (("ALB", 20), ("JBL", 24), ("FICO", 24)):
            self.assertEqual(_reconcile(symbol, common)[:2], (carrying, carrying-4))
            with self.assertRaises(ValueError):
                _reconcile(symbol, {**common, LEASE: D("4.1")})
        with self.assertRaisesRegex(ValueError, "OUTSIDE_SUBTOTAL"):
            _reconcile("ALB", {**common, LC: D(6), LEASE: D(9)})

    def test_face_to_book_and_signed_discount(self):
        from buffettvalue.debt_batch import COST, FULL, LC, LN, OFFSET
        for symbol, net, amounts in (
            ("ON", 23, {TOTAL: 25, PRINCIPAL: 25, OFFSET: 2, COST: 3, FULL: 20, LC: 1, LN: 6}),
            ("CCL", 16, {TOTAL: 25, GROSS: 25, COST: 5, FULL: 20}),
            ("AVGO", 16, {TOTAL: 20, GROSS: 25, PRINCIPAL: 25, DISCOUNT: -5, CURRENT_TOTAL: 5, INCLUSIVE: 15}),
        ):
            amounts.update({CASH: 4, CURRENT: 5, NONCURRENT: 15})
            values = {k: D(v) for k, v in amounts.items()}
            self.assertEqual(_reconcile(symbol, values)[1], net)
            for key in values.keys()-{CASH}:
                with self.assertRaises(ValueError):
                    _reconcile(symbol, {k: v for k, v in values.items() if k != key})
            with self.assertRaises(ValueError):
                _reconcile(symbol, {**values, TOTAL: D(19)})
        with self.assertRaises(ValueError):
            _reconcile("AVGO", {**values, DISCOUNT: D(5)})

    def test_commercial_paper_requires_a_documented_zero(self):
        from buffettvalue.debt_batch import CP
        values = {TOTAL: D(10), CURRENT: D(2), NONCURRENT: D(8), CASH: D(4)}
        with self.assertRaises(ValueError):
            _reconcile("NTAP", values)
        with self.assertRaises(ValueError):
            _reconcile("NTAP", {**values, CP: D(1)})
        self.assertEqual(_reconcile("NTAP", {**values, CP: D(0)})[:2], (10, 6))

    def test_transforms_must_be_explicit_and_scoped(self):
        from buffettvalue.debt_batch import CP
        root = ET.Element("root")
        unit = ET.SubElement(root, INSTANCE+"unit", id="usd")
        ET.SubElement(unit, INSTANCE+"measure").text = "iso4217:USD"
        scope = ET.SubElement(root, INSTANCE+"context", id="scope")
        entity = ET.SubElement(scope, INSTANCE+"entity")
        ET.SubElement(entity, INSTANCE+"identifier").text = "0000000042"
        period = ET.SubElement(scope, INSTANCE+"period")
        ET.SubElement(period, INSTANCE+"instant").text = "2026-03-31"
        fact = ET.SubElement(root, AMOUNT, contextRef="scope", unitRef="usd",
                             name="us-gaap:"+CP, id="cp")

        def read(**kw):
            source = dict(cik=42, report="2026-03-31")
            return _values(ET.tostring(root), source, {CP, DISCOUNT}, **kw)[0]

        for fmt, raw in (("ixt:fixed-zero", "—"), ("ixt-sec:numwordsen", "no")):
            fact.set("format", fmt)
            fact.text = raw
            self.assertEqual(read(), {CP: D(0)})
            fact.set("format", "")
            with self.assertRaises(ValueError):
                read()
        fact.set("name", "us-gaap:"+DISCOUNT)
        fact.set("sign", "-")
        fact.text = "123"
        with self.assertRaises(ValueError):
            read()
        self.assertEqual(read(signed_discount=True), {DISCOUNT: D(-123)})
        fact.attrib.pop("sign")
        with self.assertRaises(ValueError):
            read(signed_discount=True)

    def test_all_statement_rules_require_their_full_set_of_facts(self):
        from buffettvalue.debt_batch import EXTRA_TAGS, REVIEWED, NOTE_BRIDGES
        for symbol, (carrying, equations, nested) in REVIEWED.items():
            bridges = NOTE_BRIDGES.get(symbol, (None, ()))[1]
            self.assertTrue(equations or bridges)
            for label, left, right, offsets in bridges:
                self.assertTrue(label and left and offsets)
                self.assertFalse(set(left) & set(right))
                self.assertTrue(set(left + right) <= EXTRA_TAGS[symbol])
                self.assertTrue(all(type(v) is int for v in offsets))
            self.assertTrue(set(carrying) <= EXTRA_TAGS[symbol])
            self.assertNotIn(CASH, EXTRA_TAGS[symbol])
            for left, right in equations:
                self.assertFalse(set(left) & set(right))
            for component, aggregate in nested:
                self.assertNotIn(component, carrying)
            with self.assertRaises(ValueError):
                _reconcile(symbol, {CASH: D(10)})

    def test_aggregate_bridge_pinned_recomputed_and_excluded_from_receipt_mode(self):
        from hashlib import sha256
        import json
        from unittest.mock import patch
        from buffettvalue.debt_batch import FULL, COST
        from buffettvalue.issuer_diagnostics import AGGREGATE_REVIEWS, _status

        values = {TOTAL: "25", GROSS: "25", COST: "5", FULL: "20", CURRENT: "5", NONCURRENT: "15", CASH: "4"}
        evidence = dict(gross_evidence=values, net_debt_usd="16", carrying_usd="20",
                        checks=["BRIDGE_1", "BRIDGE_2", "CARRYING_SPLIT"], paper_eligible=False, end="2026-03-31")
        review = dict(source=dict(cik=1), evidence=evidence)
        scenarios = {k: dict(intrinsic_per_share=12) for k in ("central", "pessimistic", "optimistic")}
        row = dict(symbols=["CCL"], scenarios=scenarios, debt_review=review, cik=1,
                   blockers=["DEBT_AGGREGATE_MISMATCH"], debt=dict(period_end="2026-03-31"),
                   debt_batch=dict(status="RECONCILED", paper_eligible=False))

        def digest():
            return sha256(json.dumps(review, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        with self.assertRaises(ValueError):
            _status(row, allow_aggregate=True)
        with patch.dict(AGGREGATE_REVIEWS, {"CCL": digest()}):
            self.assertEqual(_status(row, allow_aggregate=True), "REVIEWED")
            with self.assertRaises(ValueError):
                _status(row)
            values[COST] = "4"
            with self.assertRaises(ValueError):
                _status(row, allow_aggregate=True)
            AGGREGATE_REVIEWS["CCL"] = digest()
            with self.assertRaises(ValueError):
                _status(row, allow_aggregate=True)


class AdditionalStatementTests(TestCase):
    def test_pinned_debt_bridges(self):
        from buffettvalue.debt_batch import LC, LN, LEASE, DUE
        for symbol, gross, facts in [
            ("PNR", 50, {TOTAL: 50, NONCURRENT: 50, PRINCIPAL: 52, ISSUE_COSTS: 2}),
            ("MGM", 58, {TOTAL: 50, NONCURRENT: 50, PRINCIPAL: 52, DISCOUNT: 2,
                         LEASE: 8, LC: 3, LN: 5}),
            ("ETN", 55, {TOTAL: 50, SHORT: 5, DUE: 6, INCLUSIVE: 44}),
            ("CRH", 63, {TOTAL: 50, SHORT: 5, CURRENT: 6, NONCURRENT: 44,
                         CURRENT_TOTAL: 11, LC: 3, LN: 5}),
        ]:
            with self.subTest(symbol=symbol):
                sample = {k: D(v) for k, v in facts.items()}
                sample[CASH] = D(12)
                self.assertEqual(_reconcile(symbol, sample)[:2], (gross, gross - 12))
                for tag in sample:
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, {k: v for k, v in sample.items() if k != tag})
                for extra in ({TOTAL: D(51)}, {BANK: D(1)}):
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, {**sample, **extra})


class GraingerNote(TestCase):
    def test_paper_is_already_in_current_maturities(self):
        amounts = {CASH: D(768000000), CURRENT: D(227000000), NONCURRENT: D(2458000000),
                   TOTAL: D(2685000000), "CommercialPaper": D(225000000)}
        gross, net, checks = _reconcile("GWW", amounts)
        self.assertEqual((gross, net), (2685000000, 1917000000))
        self.assertIn("INCLUDED_CommercialPaper", checks)
        for tag in amounts:
            with self.assertRaises(ValueError):
                _reconcile("GWW", {k: v for k, v in amounts.items() if k != tag})
        with self.assertRaises(ValueError):
            _reconcile("GWW", amounts | {"CommercialPaper": D(224000000)})
        with self.assertRaises(ValueError):
            _reconcile("GWW", amounts | {"FinanceLeaseLiability": D(1)})


class FilingBridges(TestCase):
    def test_book_values_and_lease_scope(self):
        from buffettvalue.debt_batch import LC, LN, LEASE
        cases = {
            "TYL": (1410110, {PRINCIPAL: 1437500, GROSS: 1410110, DISCOUNT: 27390}),
            "AZO": (9495648, {PRINCIPAL: 9125000, GROSS: 9125000, DISCOUNT: 46680,
                              NONCURRENT: 9078320, LEASE: 417328, LC: 114873, LN: 302455}),
            "WMT": (64292, {GROSS: 45183, SHORT: 12277, LC: 893, LN: 5939,
                            CURRENT: 3221, NONCURRENT: 41962}),
        }
        for ticker, (expected, fields) in cases.items():
            facts = {k: D(v) for k, v in fields.items()} | {CASH: D(100)}
            with self.subTest(ticker=ticker):
                self.assertEqual(_reconcile(ticker, facts)[:2], (expected, expected - 100))
                for tag in fields:
                    with self.assertRaises(ValueError):
                        _reconcile(ticker, {k: v for k, v in facts.items() if k != tag})
                with self.assertRaises(ValueError):
                    _reconcile(ticker, facts | {GROSS: facts[GROSS] + 1})


class DebtScopes(TestCase):
    def test_explicit_lease_scope_and_current_components(self):
        from buffettvalue.debt_batch import LC, LN, LEASE, CP, DUE
        cases = {
            "KDP": (29853, {CURRENT_TOTAL: 7270, CURRENT: 2840, NONCURRENT: 21595,
                            LC: 151, LN: 837, LEASE: 988}),
            "MPC": (33022, {DUE: 128, CURRENT_TOTAL: 128, INCLUSIVE: 32894}),
            "DPZ": (4885904, {DUE: 1326786, INCLUSIVE: 3559118, LEASE: 126613,
                              LC: 7681, LN: 118932}),
            "PH": (17478, {DUE: 4744, CURRENT_TOTAL: 1906, CP: 2800,
                           TOTAL: 14640, INCLUSIVE: 12734}),
        }
        for ticker, (expected, fields) in cases.items():
            facts = {k: D(v) for k, v in fields.items()} | {CASH: D(100)}
            with self.subTest(ticker=ticker):
                self.assertEqual(_reconcile(ticker, facts)[:2], (expected, expected - 100))
                for tag in fields:
                    with self.assertRaises(ValueError):
                        _reconcile(ticker, {k: v for k, v in facts.items() if k != tag})
                bad = CP if ticker == "PH" else LEASE if ticker in ("KDP", "DPZ") else DUE
                with self.assertRaises(ValueError):
                    _reconcile(ticker, facts | {bad: D(3000)})


class FilingQualification(TestCase):
    def test_components_and_cash(self):
        from buffettvalue.debt_batch import LC, LN, LEASE, DUE
        cases = {
            "COST": (7575, {CURRENT: 2248, NONCURRENT: 3914, LEASE: 1413, LC: 94, LN: 1319, PRINCIPAL: 6175}),
            "CASY": (2431527, {CURRENT: 107670, NONCURRENT: 2323857, LEASE: 114494}),
            "CRM": (39855, {CURRENT: 0, NONCURRENT: 39295, LEASE: 560, TOTAL: 39295, PRINCIPAL: 39500}),
            "FISV": (27063, {DUE: 1254, CURRENT_TOTAL: 1254, INCLUSIVE: 25809}),
        }
        for ticker, (gross, parts) in cases.items():
            factor = 1000 if ticker == "CASY" else 1000000
            values = {k: D(v * factor) for k, v in parts.items()} | {CASH: D(100)}
            with self.subTest(ticker=ticker):
                self.assertEqual(_reconcile(ticker, values)[:2], (gross * factor, gross * factor - 100))
                for tag in values:
                    with self.assertRaises(ValueError):
                        _reconcile(ticker, {k: v for k, v in values.items() if k != tag})

    def test_tasks_refuse_drift(self):
        from buffettvalue.priority_review import qualification
        row = dict(cik=1, symbols=["A"], quote={"close": 10}, quality=6, scenarios=None,
                   blockers=["SHARES_MISSING"], paper_eligible=False, companyfacts_sha256="a")
        study = dict(session="2026-12-11", years=5, scenarios=[], policy="ACCEPTANCE_ONLY",
                     issuers=[row], signal_generated=False, paper_eligible=False)
        self.assertEqual(qualification(study, study)["actions"], {"CHECK_SHARES_MISSING": 1})
        for patch in (dict(quality=4), dict(quote=None), dict(paper_eligible=True)):
            with self.assertRaises(ValueError):
                qualification(study, dict(study, issuers=[row | patch]))


class DebtCoverageWeekend(TestCase):
    def test_inclusions_and_missing_components(self):
        from buffettvalue.debt_batch import LC, LN, LEASE, DUE
        cases = {
            "CSGP": (10020, {NONCURRENT: 9940, TOTAL: 10000, DISCOUNT: 60, LEASE: 80, LC: 60, LN: 20}),
            "WDC": (7890, {CURRENT: 7890, PRINCIPAL: 7910, DISCOUNT: 20}),
            "AMT": (375787, {CURRENT: 53635, DUE: 53635, INCLUSIVE: 322152, LEASE: 142}),
            "TRGP": (198445, {TOTAL: 198445, INCLUSIVE: 192820, ISSUE_COSTS: 1244, PRINCIPAL: 187218,
                              LEASE: 7961, LC: 1115, LN: 6846}),
        }
        for ticker, (gross, parts) in cases.items():
            facts = {k: D(v * 100000) for k, v in parts.items()} | {CASH: D(100)}
            with self.subTest(ticker=ticker):
                self.assertEqual(_reconcile(ticker, facts)[:2], (gross * 100000, gross * 100000 - 100))
                for tag in parts:
                    with self.assertRaises(ValueError):
                        _reconcile(ticker, {k: v for k, v in facts.items() if k != tag})
                    with self.assertRaises(ValueError):
                        _reconcile(ticker, facts | {tag: facts[tag] + 1})


class NoteBridges(TestCase):
    def test_require_exact_no_draw_disclosure(self):
        from buffettvalue.debt_batch import NO_PAPER_NOTES, _confirm_no_paper
        for symbol, disclosure in NO_PAPER_NOTES.items():
            with self.subTest(symbol=symbol):
                doc = ET.Element("note")
                doc.text = disclosure.replace(" ", "   ")
                _confirm_no_paper(doc, symbol)
                for changed in ("", disclosure.replace("2026", "2025"),
                                disclosure.replace("no outstanding", "outstanding") if symbol == "WSM" else disclosure.replace("no commercial", "$ 5 million commercial")):
                    doc.text = changed
                    with self.assertRaisesRegex(ValueError, "NO_PAPER_DISCLOSURE_MISMATCH"):
                        _confirm_no_paper(doc, symbol)

    def test_components_and_signs(self):
        from buffettvalue.debt_batch import (
            CP, LC, LN, LEASE, PREMIUM, SWAP, UNAMORTIZED, NOTE_BRIDGES,
            COMBINED_CASH, EQUIVALENTS, RESTRICTED, RESTRICTED_CURRENT,
            CASH_INCLUDING_DISCONTINUED, DUE, ALL, FACE, OFFSET, COST,
        )
        from buffettvalue.debt_batch import GD_NET, GD_LONG, GD_COST, CURRENT_TOTAL
        # All values in USD thousands, retaining the source sign.
        cases = {
            "NOC": (15197000, {CURRENT: 764000, NONCURRENT: 14433000}),
            "CTAS": (2428845, {CURRENT: 999291, NONCURRENT: 1429554, TOTAL: 1429554,
                                GROSS: 2436600}),
            "ROL": (727149, {SHORT: 239562, PRINCIPAL: 500000, OFFSET: 6542,
                              COST: 5871, TOTAL: 487587}),
            "IEX": (1751500, {CURRENT: 400, NONCURRENT: 1751100, TOTAL: 1759000,
                              GD_COST: -7500, "OtherBorrowings": 500}),
            "GD": (7016000, {CURRENT_TOTAL: 756000, NONCURRENT: 6260000, GROSS: 7070000,
                             GD_NET: 7016000, GD_LONG: 6260000, GD_COST: 54000}),
            "IBM": (63817000, {SHORT: 7013000, DUE: 7009000, NONCURRENT: 56804000, INCLUSIVE: 56804000}),
            "CINF": (875000, {"NotesPayable": 17000, TOTAL: 791000, INCLUSIVE: 858000}),
            "MDLZ": (21743000, {SHORT: 3653000, DUE: 1739000, INCLUSIVE: 16351000,
                                 CASH_INCLUDING_DISCONTINUED: 1628000,
                                 RESTRICTED_CURRENT: 38000, COMBINED_CASH: 1666000}),
            "NXPI": (10978000, {CP: 2000000, CURRENT_TOTAL: 999000, DUE: 999000,
                                 INCLUSIVE: 9979000, ALL: 10978000, FACE: 11039000,
                                 DISCOUNT: 61000}),
            "AME": (6669387, {CURRENT_TOTAL: 639822, NONCURRENT: 6029565}),
            "ULTA": (700427, {SHORT: 700427}),
            "JKHY": (85000, {NONCURRENT: 85000}),
            "CTSH": (1552000, {SHORT: 0, NONCURRENT: 1552000}),
            "GEN": (8116000, {CURRENT: 1080000, NONCURRENT: 7036000, TOTAL: 8116000, PRINCIPAL: 8185000, DISCOUNT: 69000}),
            "WAB": (6379000, {CURRENT: 1714000, NONCURRENT: 4665000, TOTAL: 6379000}),
            "AON": (28041000, {CURRENT_TOTAL: 1722000, NONCURRENT: 26319000}),
            "AMAT": (6544000, {CURRENT: 1199000, SHORT: 1299000, NONCURRENT: 5245000}),
            "MSFT": (106454000, {CURRENT: 4391000, NONCURRENT: 31090000, TOTAL: 35481000,
                                  PRINCIPAL: 41269000, DISCOUNT: 1064000,
                                  PREMIUM: 4720000, LEASE: 70973000}),
            "PYPL": (13483000, {CURRENT_TOTAL: 2533000, CURRENT: 2333000, NONCURRENT: 10939000,
                                 LC: 5000, LN: 6000, LEASE: 11000, TOTAL: 13353000}),
            "NDSN": (1749683, {CURRENT: 10000, CP: 192000, NONCURRENT: 1529005,
                                TOTAL: 1731005, PRINCIPAL: 1744698, LC: 9920, LN: 8758}),
            "PPG": (6841000, {SHORT: 4000, LEASE: 6000, TOTAL: 6831000,
                               CURRENT_TOTAL: 686000, NONCURRENT: 6155000}),
            "ZTS": (9049000, {CP: 0, CURRENT: 750000, NONCURRENT: 8299000,
                               PRINCIPAL: 9150000, UNAMORTIZED: -81000, SWAP: -20000}),
        }
        self.assertEqual(set(cases), set(NOTE_BRIDGES))
        for symbol, (gross, parts) in cases.items():
            cash = {"IEX": 602100000, "GD": 4388000000, "GEN": 583000000, "WAB": 478000000, "MDLZ": 1628000000}.get(symbol, 99)
            if symbol == "GEN":
                parts.update({COMBINED_CASH: 589000, RESTRICTED: 6000, "Cash": 420000,
                              EQUIVALENTS: 163000})
            if symbol == "WAB":
                parts.update({COMBINED_CASH: 489000, RESTRICTED: 11000})
            facts = {k: D(v * 1000) for k, v in parts.items()}
            if symbol not in ("GEN", "WAB", "MDLZ"):
                facts[CASH] = D(cash)
            else:
                with self.assertRaises(ValueError):
                    _reconcile(symbol, facts | {CASH: D(cash)})
            with self.subTest(symbol=symbol):
                self.assertEqual(_reconcile(symbol, facts)[:2], (gross * 1000, gross * 1000 - cash))
                with self.assertRaises(ValueError):
                    _reconcile(symbol, facts | {"UnaccountedDebt": D(1)})
                for tag in parts:
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, {k: v for k, v in facts.items() if k != tag})
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, facts | {tag: facts[tag] + 1})

class SeptemberDebt(TestCase):
    def test_scoped_totals(self):
        from buffettvalue import debt_batch as b
        for symbol, amounts, expected in [
            ("GD", {b.CASH: 4388, b.CURRENT_TOTAL: 756, b.NONCURRENT: 6260, b.GROSS: 7070,
                    b.GD_NET: 7016, b.GD_LONG: 6260, b.GD_COST: 54}, (7016, 2628)),
            ("IBM", {b.CASH: 9233, b.SHORT: 7013, b.DUE: 7009,
                     b.NONCURRENT: 56804, b.INCLUSIVE: 56804}, (63817, 54584)),
            ("CINF", {b.CASH: 1239, "NotesPayable": 17, b.TOTAL: 791,
                      b.INCLUSIVE: 858}, (875, -364)),
        ]:
            values = {k: D(v)*1000000 for k, v in amounts.items()}
            self.assertEqual(b._reconcile(symbol, values)[:2],
                             tuple(D(x)*1000000 for x in expected))
            for key in values:
                with self.assertRaises(ValueError):
                    b._reconcile(symbol, {k: v for k, v in values.items() if k != key})
                if key != b.CASH:
                    with self.assertRaises(ValueError):
                        b._reconcile(symbol, dict(values, **{key: values[key]+1}))


class Publication(TestCase):
    def test_receipt_not_backdated(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        self.assertEqual(availability(["2026-12-15T20:00:00-05:00",
                                       "2026-12-11T21:00:00Z"], now),
                         "2026-12-16T01:00:00+00:00")
        for bad in ["2026-12-15", "2026-12-27T00:00:00Z"]:
            with self.assertRaises(ValueError):
                availability([bad], now)

    def test_three_scenarios(self):
        values = {s: dict(intrinsic_per_share=100)
                  for s in ("central", "pessimistic", "optimistic")}
        self.assertEqual(scenarios(values, 76)["pessimistic"]["price_gap_usd"], -1)
        del values["optimistic"]
        with self.assertRaises(ValueError):
            scenarios(values, 76)

    def test_immutable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = publish({"a": 1}, root)
            self.assertEqual(path, publish({"a": 1}, root))
            path.write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                publish({"a": 1}, root)
            self.assertEqual(path.read_bytes(), b"damaged")

class WilliamsSonomaReview(TestCase):
    def test_exact_balance_only(self):
        from buffettvalue.debt_batch import _reconcile, CASH, CURRENT
        cash = D("991634000")
        self.assertEqual(_reconcile("WSM", {CASH: cash})[:2], (0, -cash))
        for amounts in ({}, {CASH: cash + 1}, {CASH: cash, CURRENT: D(1)}):
            with self.assertRaises(ValueError):
                _reconcile("WSM", amounts)

    def test_credit_note_required(self):
        from buffettvalue.debt_batch import _confirm_no_paper
        with self.assertRaises(ValueError):
            _confirm_no_paper(ET.fromstring("<note>outstanding borrowings</note>"), "WSM")


class ProspectiveLotTests(TestCase):
    def test_exact_components_only(self):
        from buffettvalue.debt_batch import LOT
        self.assertTrue(10 <= len(LOT) <= 20)
        for symbol, (_, legs, cash_tag, cash) in LOT.items():
            with self.subTest(symbol=symbol):
                amounts = {k: D(v)*1000 for k, v in {**legs, cash_tag: cash}.items()}
                self.assertEqual(_reconcile(symbol, amounts)[1], (sum(legs.values())-cash)*1000)
                for key in amounts:
                    with self.assertRaises(ValueError):
                        _reconcile(symbol, {**amounts, key: amounts[key]+1})
                with self.assertRaises(ValueError):
                    _reconcile(symbol, {**amounts, "unclassified": D(1)})

    def test_notes_and_historical_isolation(self):
        from buffettvalue.debt_batch import LOT, DISCLOSURES
        batch = Batch.__new__(Batch)
        batch.sources, batch.prospective = LOT, False
        for symbol in LOT:
            row = dict(symbols=[symbol], blockers=["DEBT_UNRESOLVED"], scenarios={})
            self.assertEqual(batch.apply({}, row, None), "UNRECONCILED_PRESENTATION")
            self.assertFalse(row["scenarios"])
        for symbol in DISCLOSURES:
            with self.assertRaisesRegex(ValueError, "LOT_DISCLOSURE"):
                _values(b"<doc>outstanding borrowings</doc>", {}, set(), symbol=symbol)

    def test_filing_time_and_cash_flow(self):
        from buffettvalue.prospective import validate_lot_row
        day = "2026-03-10"
        filing = dict(day=day, accepted=day+"T14:00:00Z")
        issuer = dict(timeline={"a": filing}, facts=dict(observed_at="2026-12-15T00:00:00Z"))
        row = dict(quote=dict(currency="USD", split_quarantine=False, close=5),
                   shares=dict(value=1, provenance_complete=True, accessions=["a"], filed=day, end=day),
                   fcf=dict(accession="a", operating_filed=day, capex_filed=day, period_end=day,
                            provenance_complete=True, operating_cash_flow_usd=5, capex_usd=2,
                            free_cash_flow_usd=3))
        validate_lot_row(row, issuer)
        for obj, key, bad in ((filing, "accepted", "2026-12-11T00:00:00Z"),
                              (row["fcf"], "capex_usd", 3), (row["shares"], "filed", "2026-12-12"),
                              (row["quote"], "split_quarantine", True)):
            with self.assertRaises(ValueError):
                self.changed(row, issuer, obj, key, bad)

    @staticmethod
    def changed(row, issuer, obj, key, bad):
        from buffettvalue.prospective import validate_lot_row
        old = obj[key]
        try:
            obj[key] = bad
            validate_lot_row(row, issuer)
        finally:
            obj[key] = old
