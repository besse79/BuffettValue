from unittest import TestCase
from buffettvalue.sec import summarize, net_debt

class Reviewed(TestCase):
    def test_bad_instant_requires_exact_match_and_supersession(self):
        bad=dict(end='2010-06-15',val=524119635,accn='0000796343-10-000003',fy=2009,fp='FY',form='10-K',filed='2010-01-22')
        rows=[bad,dict(val=100,accn='another',end='2026-03-01',filed='2026-04-01',form='10-Q')]
        d={'cik':796343,'facts':{'dei':{'EntityCommonStockSharesOutstanding':{'units':{'shares':rows}}}}}
        with self.assertRaises(ValueError):summarize(d,'2026-03-15')
        shares=summarize(d,'2026-05-01')['shares']
        self.assertEqual(shares['value'],100)
        self.assertEqual(shares['excluded_obsolete_facts'],[bad])
        self.assertEqual(len(rows),2)
        bad['val']+=1
        with self.assertRaises(ValueError):summarize(d,'2026-05-01')

    def test_presentation_is_not_reusable_or_partial(self):
        def fact(v):
            return {'units':{'USD':[dict(form='10-Q',accn='0000796343-26-000156',filed='2026-09-22',end='2026-08-28',val=v)]}}
        g=dict(DebtCurrent=fact(1597000000),LongTermDebt=fact(4766000000),CashAndCashEquivalentsAtCarryingValue=fact(4359000000))
        d={'cik':796343,'facts':{'us-gaap':g}}
        def check():return net_debt(d,'2026-12-10')
        self.assertEqual(check()['value_usd'],2004000000)
        self.assertNotEqual(net_debt(d,'2026-09-21')['status'],'AVAILABLE')
        d['cik']=1
        self.assertNotEqual(check()['status'],'AVAILABLE')
        d['cik']=796343
        g['CommercialPaper']=fact(5)
        self.assertNotEqual(check()['status'],'AVAILABLE')
        del g['CommercialPaper']
        g['DebtCurrent']=fact(1)
        self.assertNotEqual(check()['status'],'AVAILABLE')
