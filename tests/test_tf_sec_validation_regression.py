import unittest
from datetime import datetime
from buffettvalue.sec import summarize

class SecValidationRegression(unittest.TestCase):
    def test_datetime_cutoff_rejected(self):
        with self.assertRaises(ValueError):
            summarize({}, datetime(2026,1,2))

    def test_overflow_fact_ignored(self):
        row={"filed":"2025-02-01","end":"2024-12-31","start":"2024-01-01",
             "form":"10-K","val":10**1000}
        doc={"facts":{"us-gaap":{"NetCashProvidedByUsedInOperatingActivities":
             {"units":{"USD":[row]}}}}}
        result=summarize(doc,"2026-01-02")
        self.assertEqual(result["annual_fcf"],[])
        self.assertFalse(result["paper_eligible"])
