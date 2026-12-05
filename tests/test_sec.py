import unittest
from buffettvalue.sec import summarize

def fact(value, filed, end="2025-12-31", start="2025-01-01", form="10-K"):
    return {"val": value, "filed": filed, "start": start, "end": end, "form": form}

def document():
    return {"cik": 1234, "entityName": "Example Corp", "facts": {
        "us-gaap": {
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [
                fact(100, "2026-02-15"), fact(999, "2026-08-15")]}},
            "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [
                fact(20, "2026-02-15"), fact(99, "2026-08-15")]}},
        },
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"val": 10, "filed": "2026-02-15", "end": "2025-12-31"},
            {"val": 20, "filed": "2026-08-15", "end": "2025-12-31"}]}}}
    }}

class SecTests(unittest.TestCase):
    def test_malformed_newer_annual_start_does_not_fall_back(self):
        d = document()
        rows = d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        rows.append(fact(150, "2027-02-15", end="2026-12-31", start="invalid"))
        before = summarize(d, "2027-02-14")
        self.assertEqual(before["latest_fcf_status"], "AVAILABLE")
        after = summarize(d, "2027-02-15")
        self.assertEqual(after["latest_fcf_status"], "UNRESOLVED")
        self.assertEqual(after["annual_fcf"][-1]["period_end"], "2025-12-31")

    def test_no_lookahead(self):
        r = summarize(document(), "2026-03-01")
        self.assertEqual(r["annual_fcf"][0]["free_cash_flow_usd"], 80)
        self.assertEqual(r["shares"]["value"], 10)
        self.assertFalse(r["paper_eligible"])

    def test_later_amendments_visible_only_later(self):
        r = summarize(document(), "2026-09-01")
        self.assertEqual(r["annual_fcf"][0]["free_cash_flow_usd"], 900)

    def test_before_publication(self):
        r = summarize(document(), "2026-01-01")
        self.assertEqual(r["annual_fcf"], [])
        self.assertIsNone(r["shares"])

    def test_invalid_date(self):
        with self.assertRaises(ValueError):
            summarize(document(), "2026-99-99")

    def test_short_quarter_rejected(self):
        d = document()
        d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"] = [
            fact(100, "2026-02-15", start="2025-10-01")]
        self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"], [])

    def test_mismatched_fiscal_periods_not_combined(self):
        d = document()
        d['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD'] = [fact(20, '2026-02-15', start='2025-01-02')]
        self.assertEqual(summarize(d, '2026-03-01')['annual_fcf'], [])

    def test_impossible_filing_chronology(self):
        d = document()
        d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"] = [fact(100, "2025-12-01")]
        d["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"] = [
            {"val": 10, "filed": "2025-12-01", "end": "2025-12-31"}]
        with self.assertRaisesRegex(ValueError, "period end after filing"):
            summarize(d, "2026-03-01")

    def test_negative_capex_not_used_to_inflate_fcf(self):
        d = document()
        d["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"] = [fact(-20, "2026-02-15")]
        self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"], [])

    def test_conflicting_same_day_facts_fail_closed(self):
        d = document()
        rows = d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        rows.append(fact(150, "2026-02-15"))
        for order in (rows[:], list(reversed(rows))):
            rows[:] = order
            self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"], [])
            self.assertEqual(summarize(d, "2026-09-01")["annual_fcf"][0]["free_cash_flow_usd"], 900)

    def test_identical_same_day_facts_are_not_ambiguous(self):
        d = document()
        d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"].append(fact(100, "2026-02-15"))
        self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"][0]["free_cash_flow_usd"], 80)

    def test_conflicting_share_counts_fail_closed(self):
        d = document()
        rows = d["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
        rows.append(dict(rows[0], val=11))
        for order in (rows[:], list(reversed(rows))):
            rows[:] = order
            self.assertIsNone(summarize(d, "2026-03-01")["shares"])
            self.assertEqual(summarize(d, "2026-09-01")["shares"]["value"], 20)

    def test_identical_share_counts_remain_valid(self):
        d = document()
        rows = d["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
        rows.append(dict(rows[0]))
        self.assertEqual(summarize(d, "2026-03-01")["shares"]["value"], 10)

    def test_overlapping_annual_periods_are_excluded(self):
        d = document()
        for tag, value in (("NetCashProvidedByUsedInOperatingActivities", 110),
                           ("PaymentsToAcquirePropertyPlantAndEquipment", 25)):
            d["facts"]["us-gaap"][tag]["units"]["USD"].append(
                fact(value, "2026-02-16", start="2025-01-02"))
        self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"], [])

    def test_unmatched_overlapping_period_excludes_fcf_until_known(self):
        for tag in ("NetCashProvidedByUsedInOperatingActivities",
                    "PaymentsToAcquirePropertyPlantAndEquipment"):
            with self.subTest(tag=tag):
                d = document()
                d["facts"]["us-gaap"][tag]["units"]["USD"].append(
                    fact(110, "2026-04-01", start="2025-01-02"))
                self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"][0]["free_cash_flow_usd"], 80)
                self.assertEqual(summarize(d, "2026-04-01")["annual_fcf"], [])

    def test_conflicting_unmatched_period_still_blocks_overlap(self):
        for tag in ("NetCashProvidedByUsedInOperatingActivities",
                    "PaymentsToAcquirePropertyPlantAndEquipment"):
            with self.subTest(tag=tag):
                d = document()
                rows = d["facts"]["us-gaap"][tag]["units"]["USD"]
                rows.extend([fact(110, "2026-04-01", start="2025-01-02"),
                             fact(120, "2026-04-01", start="2025-01-02")])
                self.assertEqual(summarize(d, "2026-03-31")["annual_fcf"][0]["free_cash_flow_usd"], 80)
                self.assertEqual(summarize(d, "2026-04-01")["annual_fcf"], [])
                rows.append(fact(130, "2026-05-01", start="2025-01-02"))
                self.assertEqual(summarize(d, "2026-05-01")["annual_fcf"], [])

class AccessionPairingTests(unittest.TestCase):
    def test_missing_duplicate_cannot_bridge_conflicting_known_accessions(self):
        for op_ids, cap_ids, expected in [
            ((None, "a"), (None, "b"), False),
            ((None, "a"), (None,), False),
            ((None,), (None,), True),
            ((None, "a"), (None, "a"), True),
        ]:
            with self.subTest(op_ids=op_ids, cap_ids=cap_ids):
                d = document()
                for tag, ids in (("NetCashProvidedByUsedInOperatingActivities", op_ids),
                                 ("PaymentsToAcquirePropertyPlantAndEquipment", cap_ids)):
                    rows = d["facts"]["us-gaap"][tag]["units"]["USD"]
                    rows[:] = [dict(rows[0], accn=accession) for accession in ids]
                result = summarize(d, "2026-03-01")
                self.assertEqual(bool(result["annual_fcf"]), expected)
                self.assertEqual(result["latest_fcf_status"], "AVAILABLE" if expected else "UNRESOLVED")

    def test_same_day_duplicate_accessions_are_order_independent(self):
        d = document()
        op = d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
        cap = d["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]
        op[:] = [dict(op[0], accn="a"), dict(op[0], accn="b")]
        cap[:] = [dict(cap[0], accn="b")]
        for rows in (op[:], list(reversed(op))):
            op[:] = rows
            result = summarize(d, "2026-03-01")
            self.assertEqual(result["annual_fcf"], [])
            self.assertEqual(result["latest_fcf_status"], "UNRESOLVED")

    def test_missing_or_different_accession_does_not_pair_with_known_filing(self):
        for accession in (None, "other"):
            d = document()
            op = d["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"]
            cap = d["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"]
            op[:] = [dict(op[0], accn="original")]
            cap[:] = [dict(cap[0], accn=accession)]
            with self.subTest(accession=accession):
                self.assertEqual(summarize(d, "2026-03-01")["annual_fcf"], [])

class LatestFcfStatusTests(unittest.TestCase):
    def test_invalid_later_capex_invalidates_previous_value_until_corrected(self):
        d = document()
        cap = d['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD']
        cap[:] = [fact(20, '2026-02-15'), fact(-5, '2026-04-01'), fact(25, '2026-05-01')]
        d['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD'].append(fact(100, '2026-05-01'))
        self.assertEqual(summarize(d, '2026-03-31')['annual_fcf'][0]['free_cash_flow_usd'], 80)
        invalid = summarize(d, '2026-04-01')
        self.assertEqual(invalid['latest_fcf_status'], 'UNRESOLVED')
        self.assertEqual(invalid['annual_fcf'], [])
        self.assertEqual(summarize(d, '2026-05-01')['annual_fcf'][0]['free_cash_flow_usd'], 75)

    def test_overflowing_fcf_is_unresolved(self):
        d = document()
        d['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD'] = [fact(-1e308, '2026-02-15')]
        d['facts']['us-gaap']['PaymentsToAcquirePropertyPlantAndEquipment']['units']['USD'] = [fact(1e308, '2026-02-15')]
        result = summarize(d, '2026-03-01')
        self.assertEqual(result['annual_fcf'], [])
        self.assertEqual(result['latest_fcf_status'], 'UNRESOLVED')

    def test_missing_available_and_unresolved_periods(self):
        d = document()
        self.assertEqual(summarize(d, '2026-01-01')['latest_fcf_status'], 'MISSING')
        self.assertEqual(summarize(d, '2026-03-01')['latest_fcf_status'], 'AVAILABLE')
        rows = d['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD']
        rows.append(fact(150, '2026-02-15'))
        self.assertEqual(summarize(d, '2026-03-01')['latest_fcf_status'], 'UNRESOLVED')
        self.assertEqual(summarize(d, '2026-09-01')['latest_fcf_status'], 'AVAILABLE')

class SharesStatusTests(unittest.TestCase):
    def test_missing_conflicting_and_corrected_shares(self):
        d = document()
        self.assertEqual(summarize(d, "2026-01-01")["shares_status"], "MISSING")
        rows = d["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"]["shares"]
        rows.append(dict(rows[0], val=0))
        for order in (rows[:], list(reversed(rows))):
            rows[:] = order
            result = summarize(d, "2026-03-01")
            self.assertEqual(result["shares_status"], "UNRESOLVED")
            self.assertIsNone(result["shares"])
        self.assertEqual(summarize(d, "2026-09-01")["shares_status"], "AVAILABLE")
