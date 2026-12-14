from datetime import date
from decimal import Decimal
from unittest import TestCase
from xml.etree import ElementTree as ET

from buffettvalue.debt_review import reviewed_amount
from buffettvalue.statement_notes import (AMOUNT, CASH, COMBINED, DISCOUNT, INSTANCE, NOTES,
                                           PRINCIPAL, SHORT, reconcile)


class StatementNoteTests(TestCase):
    def fixture(self, symbol):
        accession, (_, context) = next((k, v) for k, v in NOTES.items() if v[0] == symbol)
        source = dict(accession=accession, cik=1234, report="2025-01-31")
        root = ET.Element("root")
        unit = ET.SubElement(root, INSTANCE+"unit", id="usd")
        ET.SubElement(unit, INSTANCE+"measure").text = "iso4217:USD"
        scope = ET.SubElement(root, INSTANCE+"context", id=context)
        entity = ET.SubElement(scope, INSTANCE+"entity")
        ET.SubElement(entity, INSTANCE+"identifier").text = "0000001234"
        period = ET.SubElement(scope, INSTANCE+"period")
        ET.SubElement(period, INSTANCE+"instant").text = source["report"]
        if symbol == "ADSK":
            fields = [(166, CASH, 5), (200, SHORT, 6), (864, "LongTermDebt", 20),
                      (202, "NotesPayableCurrent", 4), (218, "LongTermNotesPayable", 16),
                      (862, PRINCIPAL, 21), (863, DISCOUNT, 1)]
            original = {CASH: "5000000", SHORT: "6000000", "LongTermDebt": "20000000"}
        else:
            fields = [(30, CASH, 5), (74, SHORT, 6), (78, "LongTermDebtNoncurrent", 20),
                      (783, COMBINED, 29), (730, "ttwo:ShortTermDebtGross", 7),
                      (732, "ttwo:ShortTermDebtUnamortizedDiscountPremiumAndDebtIssuanceCostsNet", 1),
                      (700, PRINCIPAL, 22), (702, DISCOUNT, 2), (733, SHORT, 6),
                      (703, "LongTermDebtNoncurrent", 20)]
            original = {CASH: "5000000", SHORT: "6000000", "LongTermDebtNoncurrent": "20000000",
                        COMBINED: "29000000"}
        for n, tag, amount in fields:
            concept = tag if ":" in tag else "us-gaap:"+tag
            ET.SubElement(root, AMOUNT, contextRef=context, unitRef="usd", scale="6",
                          id=f"f-{n}", name=concept).text = str(amount)
        review = dict(accession=accession, end=source["report"], reason="UNRESOLVED",
                      net_debt_usd=None, gross_evidence=original)
        return source, review, root

    def test_carrying_values_and_face_never_added_together(self):
        for symbol in ("TTWO", "ADSK"):
            source, review, root = self.fixture(symbol)
            result = reconcile(symbol, source, review, ET.tostring(root))
            self.assertEqual(Decimal(result["net_debt_usd"]), 21_000_000)
            self.assertEqual(Decimal(result["carrying_usd"]), 26_000_000)
            self.assertIsNone(review["net_debt_usd"])
            self.assertIsNone(reviewed_amount(dict(review=result, source=source), {}, {}, date.today(), False))

    def test_wrong_unit_identity_and_context_rejected(self):
        for key, bad in (("unitRef", "eur"), ("contextRef", "c-4"), ("sign", "-"),
                         ("scale", "3"), ("name", "us-gaap:Other")):
            source, review, root = self.fixture("ADSK")
            root[-1].set(key, bad)
            with self.assertRaises(ValueError):
                reconcile("ADSK", source, review, ET.tostring(root))
        with self.assertRaises(ValueError):
            source, review, root = self.fixture("ADSK")
            reconcile("ADSK", dict(source, cik=12345), review, ET.tostring(root))

    def test_provenance_and_adjustments_are_checked(self):
        for symbol in ("TTWO", "ADSK"):
            source, review, root = self.fixture(symbol)
            with self.assertRaises(ValueError):
                reconcile(symbol, source, dict(review, end="2025-02-01"), ET.tostring(root))
            root[-1].text = "42"
            with self.assertRaises(ValueError):
                reconcile(symbol, source, review, ET.tostring(root))
