"""Variable free-time limits, explicit budgets and optional daily peak fallback."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from affairs import (ACTIVITY_CAP, Affairs, Bill, CafePageTimeout, CafePeakUnavailable,
                     LeisureLedgerError, Plan, T, balance, fraction)
from queue_ledger import Accounts, BY_BALANCE, amounts
from queue_cycles import Cycles
from task_plan import command
from tests.test_coffee_entry import scene
from vine import VinePlan
import daily_roam


class LeisureBalance(unittest.TestCase):
    def test_counter_accepts_variable_positive_denominators_and_rejects_bad_reads(self):
        reader=Mock()
        for menu in (True,False):
            for text,want in [('0/300',0),('350/350',350),('327 / 350',327),('405／500',405),
                              ('1050/1250',1050),('9922/50000',9922),('400/350',400),
                              ('0/0',None),('5',None),('350/3O0',None),('-1/350',None),
                              ('6/9/350',None),('350/',None),('未识别',None)]:
                reader.words.return_value=[(text,0,0)]
                self.assertEqual(balance(reader,None,menu),want,text)
        reader.words.side_effect=[[],[('340/350',0,0)]]
        self.assertEqual(balance(reader,None),340)
        for menu in (True,False):
            def read(img,x,y,r,b,*args):
                return [('1050/1250' if r-x>100 else '050/125',0,0)]
            reader.words.side_effect=read
            self.assertEqual(balance(reader,None,menu),1050)
        self.assertIsNone(fraction('1000/1200'))

    def test_plus_icon_requires_exact_confirmation_in_both_crops(self):
        for menu in (True,False):
            for wide,compact,want in [
                    (['59/300+'],'59/300',59),(['327／350 ＋'],'327 / 350',327),
                    (['350/350','+'],'350/350',350),(['1050/1250+'],'1050/1250',1050),
                    (['1050/1250+'],'050/125',None),(['1050/1250','＋'],'050/125',None),
                    (['59/300+'],'59/350',None),(['59/300+'],'59/300+',None),
                    (['59/300+'],'',None),(['59/300++'],'59/300',None),
                    (['59/300','1'],'59/300',None),(['59/300+1'],'59/300',None),
                    (['351/350+'],'351/350',351),(['0/0+'],'0/0',None)]:
                reader=Mock()
                reader.words.side_effect=[[(t,0,0) for t in wide],[(compact,0,0)]]
                with self.subTest(menu=menu,wide=wide,compact=compact):
                    self.assertEqual(balance(reader,None,menu),want)

    def test_cli_explicit_limits_and_daily_limits(self):
        for task in ('vine','coffee'):
            for n in (350,600,12000):
                self.assertEqual(command(['--task',task,'--budget',str(n)]).budget,n)
            with self.assertRaises(ValueError):command(['--task',task,'--budget','-5'])
        for task in ('hotel','daily'):
            with self.assertRaises(ValueError):command(['--task',task,'--budget','360'])
        cli=command(['--coffee','--coffee-rounds=20','--budget=400'])
        self.assertEqual(Plan('daily',cli.coffee_rounds,cli.budget).rounds,20)
        with self.assertRaises(ValueError):command(['--coffee','--coffee-rounds=20'])
        self.assertEqual(VinePlan(claim=True,budget=550).max_starts,110)
        with self.assertRaises(ValueError):VinePlan(claim=True,budget=351)
        with self.assertRaises(ValueError):Plan('peak',1,350,daily_activity=True)
        with self.assertRaises(ValueError):Plan('peak',None,BY_BALANCE,reserve=-1)
        with self.assertRaises(ValueError):Plan('peak',1,BY_BALANCE)
        self.assertEqual(Plan('peak',1,ACTIVITY_CAP,daily_activity=True).budget,30)

    def test_queue_spends_past_300_and_preserves_resume_guard(self):
        for key,mode,fee in [('coffee','peak',2),('vine','repeat',5)]:
            journal=SimpleNamespace(active=key,blocked=False,save=Mock())
            book=Accounts(journal)
            caps={'leisure':BY_BALANCE}
            settings=dict(mode=mode,rounds=None)
            if key=='coffee':settings['reserve']=400
            ledger=book.open(key,caps,settings)
            for _ in range(305):
                ledger.reserve('leisure',fee)
                ledger.commit('leisure',fee)
            self.assertEqual(ledger.rounds,305)
            self.assertLessEqual(len(ledger.row['steps']),300)
            restored=Accounts(journal)
            restored.load(book.snapshot(),key)
            resumed=restored.open(key,caps,settings)
            self.assertEqual(resumed.spent('leisure'),305*fee)
            with self.assertRaises(RuntimeError):resumed.reserve('leisure',fee)
            cycles=Cycles()
            cycles.used={key:{'leisure':350}}
            self.assertEqual(cycles.remaining(key,caps),caps)
            self.assertEqual(cycles.remaining(key,{'leisure':400}),{'leisure':50})
            with self.assertRaises(ValueError):amounts(caps,key)
        with self.assertRaises(ValueError):amounts(caps,'daily',caps=True)

    def test_coffee_live_balance_stops_at_reserve_without_300_ceiling(self):
        for budget,expected in ((BY_BALANCE,340),(320,320)):
            t=Affairs(Mock(),Mock(),Mock(),Plan('daily',None,budget,reserve=350),Mock())
            t.wait=Mock()
            t.enter=Mock(return_value='claim')
            t.read_bill=Mock(side_effect=lambda:Bill(700-t.spent,1,1,20,20000,False))
            t.pay_and_verify=Mock(side_effect=lambda b:b.balance-b.cost)
            with patch('affairs.click720'):
                t.run()
            self.assertEqual(t.spent,expected)
            self.assertEqual(t.done,expected//20)
            with self.assertRaises(LeisureLedgerError):t.collect()

    def test_peak_unavailable_requires_stable_source_menu(self):
        menu=scene('cafe','daily','start')
        for after,kind in ((menu,CafePeakUnavailable),(scene(),CafePageTimeout)):
            bridge=Mock()
            bridge.grab.side_effect=[menu,after]
            bridge.stop.wait.return_value=False
            t=Affairs(bridge,Mock(),Mock(),Plan('peak',1,30,daily_activity=True),Mock())
            t.menu_action=Mock()
            t.wait=Mock(side_effect=CafePageTimeout('未切换'))
            with self.assertRaises(kind):t.start_menu('daily',menu)
            t.menu_action.assert_called_once_with('to_peak')
            self.assertEqual(t.spent,0)
            bridge.click.assert_not_called()

    def test_disabled_peak_button_on_arrival(self):
        frame=scene('cafe','peak','peak_start')
        x,y=T['xy_peak_start']
        h,w=T['peak_start'].shape
        frame[y:y+h,x:x+w]//=2
        bridge=Mock()
        bridge.grab.return_value=frame
        bridge.stop.wait.return_value=False
        t=Affairs(bridge,Mock(),Mock(),Plan('peak',1,30,daily_activity=True),Mock())
        with patch('affairs.time.monotonic',side_effect=[0,.1,1.1,1.2]):
            with self.assertRaises(CafePeakUnavailable):t.wait({'daily','peak'},8,'预期菜单')
        bridge.click.assert_not_called()

    def test_only_daily_skips_blocked_peak_and_closes_verified_menu(self):
        for changed in (False,True):
            route=Mock()
            route.job.ledger=None
            route.book.coffee_skipped=False
            with (patch('coffee.core.load_config'),patch('coffee.Bridge') as bridge,
                  patch('affairs.CafeBot'),patch('affairs.click720') as close,
                  patch('affairs.Affairs.run',side_effect=CafePeakUnavailable('未解锁'))):
                bridge.return_value.grab.return_value=scene() if changed else scene('cafe','daily','start')
                if changed:
                    with self.assertRaises(CafePeakUnavailable):daily_roam.run_coffee(route)
                    close.assert_not_called()
                else:
                    self.assertEqual(daily_roam.run_coffee(route),0)
                    self.assertTrue(route.book.coffee_skipped)
                    self.assertEqual(close.call_args.args[1:],(1230,42))
                    self.assertTrue(close.call_args.kwargs['entry_check']())
                bridge.return_value.close.assert_called_once()
