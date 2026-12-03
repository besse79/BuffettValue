import unittest

from buffettvalue.research_cli import evaluate
from test_research_cli import inputs


class ProvenanceGateTests(unittest.TestCase):
    def test_gate_blocks_both_screens_and_preserves_valuations(self):
        doc, payload = inputs()
        payload['dcf_scenarios'] = [dict(name='base', growth=.03, discount=.1,
                                         terminal_growth=.02, years=10)]
        baseline = evaluate(doc, payload)
        gated = evaluate(doc, {**payload, 'require_filing_provenance': True})
        row = gated['observations'][1]
        self.assertTrue(baseline['observations'][1]['screen_selected'])
        self.assertIsNone(row['screen_selected'])
        self.assertEqual(row['dcf'], baseline['observations'][1]['dcf'])
        self.assertIn('FCF_PROVENANCE_INCOMPLETE', row['screen_reasons'])
        self.assertIn('SHARES_PROVENANCE_INCOMPLETE', row['screen_reasons'])
        self.assertIsNone(row['dcf_scenarios'][0]['screen_selected'])
        self.assertEqual(gated['scenario_screens'][0]['selected'], 0)
        self.assertFalse(gated['paper_eligible'])
        self.assertFalse(gated['point_in_time_verified'])

    def test_gate_uses_all_five_years_and_shares_at_each_cutoff(self):
        doc, payload = inputs()
        for tag in doc['facts']['us-gaap'].values():
            for row in tag['units']['USD']:
                row['accn'] = row['filed']
        shares = doc['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        for row in shares:
            row['accn'] = row['filed']
        payload['require_filing_provenance'] = True
        self.assertTrue(evaluate(doc, payload)['observations'][1]['screen_selected'])
        shares[0].pop('accn')
        row = evaluate(doc, payload)['observations'][1]
        self.assertEqual(row['screen_reasons'], ['SHARES_PROVENANCE_INCOMPLETE'])
        shares[0]['accn'] = shares[0]['filed']
        for tag in doc['facts']['us-gaap'].values():
            next(r for r in tag['units']['USD'] if r['end'] == '2022-12-31').pop('accn')
        row = evaluate(doc, payload)['observations'][1]
        self.assertEqual(row['screen_reasons'], ['FCF_PROVENANCE_INCOMPLETE'])
        for invalid in (1, None, 'true'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                evaluate(doc, {**payload, 'require_filing_provenance': invalid})


if __name__ == '__main__':
    unittest.main()
