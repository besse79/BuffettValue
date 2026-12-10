import unittest
from buffettvalue.valuation import dcf, evaluate_dcf_scenarios

class DCFTest(unittest.TestCase):
 def test_value_and_no_trade(self):
  result=dcf(100,0.03,0.10,0.02,10,200,100,10)
  self.assertTrue(result['intrinsic_per_share']>0)
  self.assertFalse(result['paper_eligible'])
 def test_terminal_growth_cannot_exceed_discount(self):
  with self.assertRaises(ValueError): dcf(100,0.03,0.05,0.05,10,200,100,10)

 def test_invalid_horizon(self):
  for years in (True, 2.5, 0, 16):
   with self.subTest(years=years), self.assertRaises(ValueError):
    dcf(100,0.03,0.10,0.02,years,200,100,10)
 def test_invalid_terminal_growth(self):
  for growth in (-1,-1.1):
   with self.assertRaises(ValueError): dcf(100,0.03,0.10,growth,10,200,100,10)
 def test_boolean_financial_input(self):
  with self.assertRaises(ValueError): dcf(True,0.03,0.10,0.02,10,200,100,10)

 def test_extreme_inputs_do_not_return_nonfinite_values(self):
  for args in ((1e308, 1., .1, .02, 10, 0, 1, 1),
               (1, .03, .1, .02, 10, 0, 1e-308, 1e308)):
   with self.subTest(args=args), self.assertRaises(ValueError):
    dcf(*args)

class DCFAuditTest(unittest.TestCase):
 def test_forecast_and_terminal_bridge(self):
  result = dcf(100, 0.1, 0.2, 0.02, 2, 20, 10, 5)
  forecast = result['projections']
  self.assertEqual([row['year'] for row in forecast], [1, 2])
  self.assertAlmostEqual(forecast[0]['free_cash_flow'], 110)
  self.assertAlmostEqual(forecast[1]['free_cash_flow'], 121)
  self.assertAlmostEqual(forecast[0]['present_value'], 110 / 1.2)
  self.assertAlmostEqual(forecast[1]['present_value'], 121 / 1.2**2)
  self.assertAlmostEqual(result['forecast_present_value'], sum(row['present_value'] for row in forecast))
  self.assertAlmostEqual(result['terminal_value'], 121 * 1.02 / (0.2 - 0.02))
  self.assertAlmostEqual(result['terminal_present_value'], result['terminal_value'] / 1.2**2)
  self.assertAlmostEqual(result['enterprise_value'], result['forecast_present_value'] + result['terminal_present_value'])
  self.assertAlmostEqual(result['terminal_share_of_enterprise_value'],
                         result['terminal_present_value'] / result['enterprise_value'])
  self.assertAlmostEqual(result['equity_value'], result['enterprise_value'] - 20)
  self.assertAlmostEqual(result['intrinsic_per_share'], result['equity_value'] / 10)

 def test_negative_fcf_and_net_cash_are_visible(self):
  result = dcf(-100, 0, 0.1, 0.02, 1, -50, 10, 5)
  self.assertLess(result['projections'][0]['present_value'], 0)
  self.assertAlmostEqual(result['equity_value'], result['enterprise_value'] + 50)
  self.assertIsNone(result['margin_of_safety'])
  self.assertIsNone(result['terminal_share_of_enterprise_value'])

 def test_terminal_share_is_independent_of_debt_and_undefined_for_zero_fcf(self):
  base = dcf(100, .03, .1, .02, 10, 0, 10, 5)
  indebted = dcf(100, .03, .1, .02, 10, 100000, 10, 5)
  self.assertEqual(base['terminal_share_of_enterprise_value'], indebted['terminal_share_of_enterprise_value'])
  self.assertGreater(base['terminal_share_of_enterprise_value'], 0)
  self.assertLess(base['terminal_share_of_enterprise_value'], 1)
  self.assertIsNone(dcf(0, .03, .1, .02, 10, -50, 10, 5)['terminal_share_of_enterprise_value'])


class DCFScenarioTests(unittest.TestCase):
 def setUp(self):
  self.args = dict(
   filed_inputs={
    'free_cash_flow': {'value':100,'filed_at':'2025-02-15','period_end':'2024-12-31','accession':'0000001234-25-000005'},
    'shares': {'value':10,'filed_at':'2025-02-15','period_end':'2024-12-31','accession':'0000001234-25-000005'},
    'net_debt': {'value':20,'filed_at':'2025-02-15','period_end':'2024-12-31','accession':'0000001234-25-000005'},
   },
   price=5, sec_cutoff='2026-11-30',
   quality_score=5, quality_max_score=6,
   signal_at='2026-12-01T21:00:00Z',
   scenarios=[
    {'name':'downside','growth':0.0,'discount':0.20,'terminal_growth':0.0,'years':5},
    {'name':'base','growth':0.03,'discount':0.15,'terminal_growth':0.01,'years':10},
   ],
  )

 def test_all_explicit_scenarios_must_pass_existing_quality_and_mos_gates(self):
  result = evaluate_dcf_scenarios(**self.args)
  self.assertEqual(result['status'], 'RESEARCH_GATES_PASSED')
  self.assertEqual(result['minimum_quality_score'], 4)
  self.assertEqual(result['minimum_margin_of_safety'], 0.25)
  self.assertEqual([row['name'] for row in result['scenarios']], ['downside','base'])
  self.assertEqual(result['filed_inputs']['free_cash_flow']['accession'],
                   self.args['filed_inputs']['free_cash_flow']['accession'])
  self.assertFalse(result['paper_eligible'])
  self.assertFalse(result['live_execution_authorized'])

 def test_weakest_scenario_controls_and_low_quality_excludes(self):
  weak = dict(self.args, price=100)
  result = evaluate_dcf_scenarios(**weak)
  self.assertEqual(result['status'], 'EXCLUDED')
  self.assertEqual(result['reason'], 'DCF_SCENARIO_MARGIN_OF_SAFETY_BELOW_MINIMUM')
  low_quality = dict(self.args, quality_score=3)
  result = evaluate_dcf_scenarios(**low_quality)
  self.assertEqual(result['reason'], 'QUALITY_SCORE_BELOW_MINIMUM')

 def test_missing_assumptions_or_future_filing_fail_closed(self):
  missing = dict(self.args, scenarios=[{'name':'base','growth':0.03}])
  with self.assertRaisesRegex(ValueError, 'explicit assumptions'):
   evaluate_dcf_scenarios(**missing)
  future_filing = {**self.args, 'filed_inputs':dict(self.args['filed_inputs'])}
  future_filing['filed_inputs']['free_cash_flow'] = dict(
   self.args['filed_inputs']['free_cash_flow'], filed_at='2026-12-01',
   period_end='2026-06-30', accession='0000001234-26-000001')
  with self.assertRaisesRegex(ValueError, 'outside the SEC point-in-time cutoff'):
   evaluate_dcf_scenarios(**future_filing)

 def test_filing_cutoff_uses_utc_date_when_signal_offset_crosses_midnight(self):
  offset_crossing = dict(self.args, sec_cutoff='2026-11-30',
                         signal_at='2026-12-01T00:30:00+02:00')
  with self.assertRaisesRegex(ValueError, 'cutoff must precede the signal UTC date'):
   evaluate_dcf_scenarios(**offset_crossing)
