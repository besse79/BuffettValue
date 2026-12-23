from decimal import Decimal
from unittest import TestCase

from buffettvalue.restricted_cash import (
    AVAILABLE, BANK, COMBINED_CASH, DEPOSITS, INVESTMENTS, RESTRICTED, availability, split,
)


class RestrictedCash(TestCase):
    def test_components_and_different_balance_sheet_scopes(self):
        for symbol, expected, amounts in (
            ("AXP", 43037, {BANK: 3669, DEPOSITS: 39294, INVESTMENTS: 240,
                            RESTRICTED: 166, COMBINED_CASH: 43203}),
            ("COF", 48889, {BANK: 4950, DEPOSITS: 43939, AVAILABLE: 48889,
                            RESTRICTED: 442, COMBINED_CASH: 49331}),
        ):
            values = {k: Decimal(v) * 1000000 for k, v in amounts.items()}
            self.assertEqual(split(symbol, values), expected * 1000000)
            for tag in values:
                for wrong in (Decimal(0), values[tag] + 1, Decimal("NaN")):
                    with self.assertRaises(ValueError):
                        split(symbol, values | {tag: wrong})
                with self.assertRaises(ValueError):
                    split(symbol, {k: v for k, v in values.items() if k != tag})
            with self.assertRaises(ValueError):
                split(symbol, values | {"Other": Decimal(0)})

    def test_last_receipt_governs_even_after_filing(self):
        accepted = "2026-10-23T16:26:51Z"
        latest = "2026-12-15T21:19:30.408589+00:00"
        receipts = [latest, "2026-12-11T00:00:00Z"]
        self.assertEqual(availability(accepted, receipts, latest), latest)
        for cutoff in ("2026-12-15T21:19:30.408588Z", "2026-12-11T23:59:59Z",
                       "2026-12-16T00:00:00"):
            with self.assertRaises(ValueError):
                availability(accepted, receipts, cutoff)
        with self.assertRaises(ValueError):
            availability(accepted, receipts + ["2026-10-01T00:00:00Z"], latest)
