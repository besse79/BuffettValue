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
