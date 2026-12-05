import unittest
from buffettvalue.valuation import dcf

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
