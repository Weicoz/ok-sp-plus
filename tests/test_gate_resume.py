"""Read-only tests for resuming a budgeted daily run at a verified gate."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

import daily
import daily_vision as dv
from daily import Daily, Ledger, Route, approach_gate, start_stage
from entry import Cue
from daily_vision import Plan


class GateResume(TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.plan=Plan(group='潜质探索',name='凝结实验',budget=90,rewards=False)

    def patches(self, *, gate=(521,165), open_prompt=True, scene='', active=False):
        return (
            patch('daily.dv.navigation',return_value=''),
            patch('daily.dv.scene',return_value=scene),
            patch('daily.active',return_value=active),
            patch('daily.dv.weekly_complete',return_value=False),
            patch('daily.service_screen',return_value=''),
            patch('daily.dv.cafe_exit_dialog',return_value=None),
            patch('daily.dv.pin_dialog',return_value=None),
            patch('daily.return_navigation.available',return_value=False),
            patch('daily.dv.gate',return_value=gate),
            patch('daily.dv.prompt',
                  side_effect=lambda img,kind,reader=None:kind=='take' and False or
                  (kind=='open' and open_prompt)),
        )

    def test_start_stage_accepts_only_budgeted_exact_gate_and_open_prompt(self):
        reader=Mock()
        ps=self.patches()
        with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8] as gate,ps[9] as prompt:
            self.assertEqual(start_stage(self.img,reader,self.plan),'gate')
            self.assertEqual(start_stage(self.img,reader,Plan(budget=0,rewards=False)),'')
            self.assertEqual(prompt.call_args_list[-1].args[1],'open')
        for kwargs in (dict(gate=None),dict(open_prompt=False),dict(scene='claim'),
                       dict(scene='result'),dict(scene='detail')):
            ps=self.patches(**kwargs)
            with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8] as gate,ps[9]:
                self.assertEqual(start_stage(self.img,reader,self.plan),'',kwargs)

    def test_partial_title_wrong_category_and_purchase_conflict_cannot_match(self):
        reader=Mock()
        good=[('凝结实验',521,165),('潜质探索',520,199)]
        reader.words.return_value=good
        self.assertEqual(dv.gate(reader,self.img,self.plan),(521,165))
        for rows in ([('凝结',521,165),('潜质探索',520,199)],
                     [('凝结实验',521,165),('日常筹备',520,199)],
                     good+[('购买',510,190)],
                     good+[('确认',510,190)],
                     good+[('结算',510,190)]):
            reader.words.return_value=rows
            self.assertIsNone(dv.gate(reader,self.img,self.plan),rows)

    def test_daily_detect_reports_gate_resume_with_clear_budget(self):
        job=Daily()
        job.plan=self.plan
        job.book=Ledger(job.plan)
        layout=Mock()
        layout.frame.side_effect=lambda raw:raw
        ps=self.patches()
        with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8],ps[9], \
                patch('daily.Viewport.detect',return_value=layout), \
                patch.object(daily.Entry,'detect',return_value=Cue('idle')):
            self.assertEqual(job.detect(self.img,False,Mock()),Cue('resume',stage='gate'))
            job.book.pending=30
            self.assertEqual(job.detect(self.img,False,Mock()),Cue('idle'))
            job.book=Ledger(job.plan)
            job.book.confirmed=90
            self.assertEqual(job.detect(self.img,False,Mock()),Cue('idle'))

    def test_gate_approach_needs_two_frames_and_checks_detail_before_entering(self):
        r=Mock(plan=self.plan,book=Ledger(self.plan),reader=Mock(),
               follow_pin=False,switching=False,at_detail=False)
        r.send=Mock()
        r.todo=Mock()
        r.click=Mock()
        r.page=Mock()
        r.note=Mock()
        info=(self.plan.name,2,30,120)
        reasons=[]
        def stable(read,reason,*args,**kwargs):
            reasons.append(reason)
            if reason=='未能核对当前位置':
                first,second=read(self.img),read(self.img)
                self.assertEqual(first,second)
                return first
            return info
        r.stable=stable
        ps=self.patches()
        with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8], \
                patch('daily.dv.open_prompt',return_value='open') as prompt:
            self.assertTrue(Route.select(r))
        self.assertEqual(reasons,['未能核对当前位置','无法确认入口对应的副本'])
        r.send.assert_called_once_with('F')
        r.todo.assert_not_called()
        r.click.assert_not_called()
        self.assertTrue(r.at_detail)
        self.assertEqual(r.book.confirmed,0)
        self.assertEqual(r.book.limit,90)
        prompt.assert_called()
        # A wrong name/price detail still leaves the gate via the menu route.
        r=Mock(plan=self.plan,book=Ledger(self.plan),reader=Mock(),
               follow_pin=False,switching=False,at_detail=False)
        r.send=Mock(); r.todo=Mock(); r.click=Mock(); r.page=Mock(); r.note=Mock()
        def wrong(read,reason,*args,**kwargs):
            if reason=='未能核对当前位置':
                self.assertEqual(read(self.img),'open')
                return 'open'
            if reason=='无法确认入口对应的副本':
                return ('其他副本',2,30,120)
            raise RuntimeError('stop after wrong detail')
        r.stable=wrong
        ps=self.patches()
        with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8], \
                patch('daily.dv.open_prompt',return_value='open'), \
                self.assertRaisesRegex(RuntimeError,'wrong detail'):
            # The route must stop rather than enter the wrong dungeon.
            Route.select(r)
        r.send.assert_any_call('menu')
        r.todo.assert_called_once_with('training')
        self.assertFalse(r.at_detail)

    def test_approach_gate_rejects_unknown_hud_without_prompt_or_marker(self):
        for kwargs in (dict(gate=None),dict(open_prompt=False)):
            r=Mock(plan=self.plan,reader=Mock(),follow_pin=False)
            r.send=Mock()
            r.stable=Mock(side_effect=lambda read,reason,*a,**k:read(self.img))
            ps=self.patches(**kwargs)
            with ps[0],ps[1],ps[2],ps[3],ps[4],ps[5],ps[6],ps[7],ps[8],ps[9], \
                    patch('daily.dv.open_prompt',
                          return_value='open' if kwargs.get('open_prompt',True) else None):
                self.assertFalse(approach_gate(r))
            r.send.assert_not_called()

    def test_gate_initial_page_skips_home_and_uses_normal_route(self):
        r=Route.__new__(Route)
        r.plan=Plan(budget=30,rewards=False)
        r.book=Ledger(r.plan)
        r.free=0
        r.reader=None
        for name in ('note','page','home','send','click','stable','attack','cam','battle',
                     'select','setup','enter','estate','gifts','battle_pass','stages'):
            setattr(r,name,Mock())
        r.page.return_value='gate'
        r.select.return_value=False
        r.execute()
        r.home.assert_not_called()
        r.setup.assert_called_once()
        r.select.assert_called_once()
        r.send.assert_not_called()
        r.click.assert_not_called()
