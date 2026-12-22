"""Key binding validation, persistence, actions synchronization and page tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import actions
from key_bindings import (ACTIONS, CATALOG, DEFAULTS, FILE, OPTIONS, KeyBindings,
                          build_maps, key_codes, normalize_key, read_bindings,
                          recover_bindings, validate_binding, validate_bindings)


class KeyBase(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self._scans=dict(actions.SCANS)
        self._virtual=dict(actions.VIRTUAL)
        self.addCleanup(self._restore)

    def _restore(self):
        actions.SCANS.clear()
        actions.SCANS.update(self._scans)
        actions.VIRTUAL.clear()
        actions.VIRTUAL.update(self._virtual)


class Validation(KeyBase):
    def test_preserves_legacy_bindings_and_reloads_swapped_movement(self):
        original={'F':'G','todo':'F3'}
        self.assertEqual(recover_bindings(original),dict(DEFAULTS,**original))
        bindings=dict(DEFAULTS,walk='Up',left='D',right='A',back='K')
        self.assertEqual(recover_bindings(bindings),bindings)
        for key in ('F8','Escape','Ctrl','Shift','Space','8','F3','F'):
            with self.assertRaises(ValueError):validate_binding('walk',key,bindings)

    def test_arrow_key_includes_extended_flag_and_near_alias(self):
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.set_binding('walk','Up'),'Up')
        self.assertEqual(actions.SCANS['near'],actions.SCANS['walk'])
        self.assertEqual(actions.VIRTUAL['near'],0x26)
        with patch('actions.u.SendInput',return_value=1) as send:
            actions.send('near',False)
            actions.send('walk',True)
        self.assertEqual([(c.args[1]._obj.event.key.scan,c.args[1]._obj.event.key.flags)
                          for c in send.call_args_list],[(0x48,9),(0x48,11)])
        kb.reset()
        self.assertEqual(actions.VIRTUAL['near'],ord('W'))

    def test_key_codes_match_action_defaults(self):
        self.assertEqual(key_codes('F'),(0x21,ord('F')))
        self.assertEqual(key_codes(' f '),(0x21,ord('F')))
        self.assertEqual(key_codes('F2'),(60,0x71))
        self.assertEqual(key_codes('1'),(2,ord('1')))
        self.assertEqual(key_codes('Space'),(57,0x20))
        self.assertEqual(key_codes('Shift'),(42,0x10))
        self.assertEqual(normalize_key('esc'),'Escape')
        with self.assertRaises(ValueError):
            normalize_key('不存在')
        with self.assertRaises(ValueError):
            normalize_key(None)

    def test_rejects_duplicate_motion_and_reserved_keys(self):
        current=dict(DEFAULTS)
        for bad in ('Q','W','A','S','D','Up','Left','F8','F1','Escape','Tab'):
            with self.assertRaises(ValueError):
                validate_binding('F',bad,current)
        self.assertEqual(validate_binding('F','G',current),'G')
        duplicate=dict(DEFAULTS)
        duplicate['dodge']=duplicate['F']
        with self.assertRaises(ValueError):
            validate_bindings(duplicate)
        missing=dict(DEFAULTS)
        del missing['F']
        with self.assertRaises(ValueError):
            validate_bindings(missing)
        self.assertEqual(validate_bindings(DEFAULTS),DEFAULTS)
        scans,virtual=build_maps(DEFAULTS)
        self.assertEqual(scans['Space'],57)
        self.assertEqual(virtual['settings_next'],ord('E'))

    def test_recover_keeps_valid_rows_and_rejects_bad_ones(self):
        out=recover_bindings({'F':'G','settings_prev':'Z','settings_next':'G',
                              'todo':'F8','hotel_card':3,'dodge':'W','extra':'X'})
        self.assertEqual(out['F'],'G')
        self.assertEqual(out['settings_prev'],'Z')
        self.assertEqual(out['settings_next'],'E')
        self.assertEqual(out['todo'],'F2')
        self.assertEqual(out['hotel_card'],'2')
        self.assertEqual(out['dodge'],'Shift')
        self.assertEqual(recover_bindings([]),DEFAULTS)


class Prompts(KeyBase):
    def test_quest_requires_matching_badge_and_matching_named_target(self):
        from quest import Quest,Objective
        obj=Objective('桥上的调查','询问莉莉丝',3)
        with (patch('quest.score',return_value=.93),patch('quest.marker',return_value=(640,150)),
              patch('quest.read_quest',return_value=obj),patch('quest.match') as template):
            for badges,text,ok in [
                    ([('G',632,375)],'莉莉丝',True),
                    ([('F',632,375)],'莉莉丝',False),
                    ([('G',632,375),('F',632,405)],'莉莉丝',False),
                    ([('G',632,375)],'陌生人',False),
                    ([('G',632,375)],'商店',False),
                    ([], '莉莉丝',False)]:
                self.v.words.side_effect=[badges,[(text,742,375)]]
                seen=Quest().scan(self.img,self.v,dict(navigate=True),10,True)
                self.assertEqual(bool(seen.action),ok)
                if ok:self.assertEqual((seen.action,seen.point),('F',(1264,750)))
            obj.text='开启宝箱'
            self.v.words.side_effect=[[('G',632,375)],[('开启宝箱',742,375)]]
            self.assertFalse(Quest().scan(self.img,self.v,dict(navigate=True),10,True).action)
            template.assert_not_called()

    def test_single_dialogue_requires_same_row_without_alternatives(self):
        from quest import option
        with patch('quest.score',side_effect=lambda g,k,r: .95 if k=='speech' else .1):
            for key,y,ok in [('G',465,True),('F',465,False),('G',490,False)]:
                self.v.words.side_effect=[[('发生什么事',892,465)],[(key,770,y)]]
                self.assertEqual(bool(option(self.v,self.img,self.img[:,:,0]).action),ok)
            for words in [[('前往商店',892,465)],[('选项一',892,465),('选项二',892,515)]]:
                self.v.words.side_effect=[words]
                self.assertFalse(option(self.v,self.img,self.img[:,:,0]).action)

    def test_custom_badge_normalization_and_ambiguity(self):
        from vision import interaction_badge
        for key,text in [('G','【ｇ】'),('F3','[Ｆ３]'),('F3','f3'),('H','(H)')]:
            self.kb.set_binding('F',key)
            self.assertTrue(interaction_badge(self.img,None,[(text,632,375)]))
            self.assertFalse(interaction_badge(self.img,None,[(text,632,375),('F',632,375)]))
            self.assertFalse(interaction_badge(self.img,None,[(text,732,375)]))
            self.assertFalse(interaction_badge(self.img,None,[(text+'领取',632,375)]))

    def setUp(self):
        super().setUp()
        import numpy as np
        self.img=np.zeros((720,1280,3),dtype=np.uint8)
        self.v=Mock()
        self.kb=KeyBindings(None,self.folder)
        self.kb.set_binding('F','G')

    def test_daily_requires_matching_key_and_action(self):
        import daily_vision as dv
        with patch('daily_vision.locate',return_value=(718,375)) as match:
            for key,x,ok in [('F',632,False),('G',702,False),('G',632,True)]:
                self.v.words.return_value=[(key,x,375)]
                for what in ('open','take'):
                    self.assertEqual(dv.prompt(self.img,what,self.v),ok)
            match.return_value=None
            self.assertFalse(dv.prompt(self.img,'open',self.v))
            match.return_value=(718,375)
            self.kb.reset()
            self.v.words.reset_mock()
            self.assertTrue(dv.prompt(self.img,'open',self.v))
            self.v.words.assert_not_called()

    def test_training_prompt_checks_action_and_key_on_same_row(self):
        import daily_vision as dv
        def put(key):
            x,y=dv.T['xy_'+key]
            h,w=dv.T[key].shape
            self.img[y:y+h,x:x+w]=dv.T[key][:,:,None]
        self.kb.reset()
        for suffix in ('','_dim'):
            self.img.fill(0)
            put('key'+suffix)
            put('open'+suffix)
            self.assertEqual(dv.open_prompt(self.img,self.v),'open')
        self.v.words.assert_not_called()
        self.img.fill(0)
        put('key')
        for text,y in [('领取奖励',375),('开启历练',399),('开启宝箱',375)]:
            self.v.words.return_value=[(text,740,y)]
            self.assertIsNone(dv.open_prompt(self.img,self.v))
        self.v.words.return_value=[('开启历练',740,375)]
        self.assertEqual(dv.open_prompt(self.img,self.v),'open')
        self.img.fill(0)
        put('open')
        self.v.words.return_value=[('F',632,375)]
        self.assertEqual(dv.open_prompt(self.img,self.v),'open')
        self.kb.set_binding('F','G')
        self.assertEqual(dv.open_prompt(self.img,self.v),'check_key')
        self.v.words.return_value=[('G',632,375)]
        self.assertEqual(dv.open_prompt(self.img,self.v),'open')

    def test_training_gate_occluded_key_needs_action_and_default_binding(self):
        import daily_vision as dv
        self.kb.reset()
        self.img.fill(0)
        self.v.words.return_value=[]
        self.img[367:385,620:638]=dv.T['key'][:,:,None]
        self.img[367:385,635:641]=255
        self.assertIsNone(dv.open_prompt(self.img,self.v))
        x,y=dv.T['xy_open']
        h,w=dv.T['open'].shape
        self.img[y:y+h,x:x+w]=dv.T['open'][:,:,None]
        self.assertFalse(dv.locate(dv.gray(self.img),'key',(611,352,651,398),.70))
        self.assertEqual(dv.open_prompt(self.img,self.v),'open')
        self.kb.set_binding('F','G')
        self.assertEqual(dv.open_prompt(self.img,self.v),'check_key')

    def test_partial_gate_caption_requires_key_and_matching_strokes(self):
        import daily_vision as dv
        self.kb.reset()
        self.img.fill(0)
        self.img[366:385,707:772]=dv.T['open'][:,:,None]
        self.img[378:385,724:729]=230
        self.assertFalse(dv.locate(dv.gray(self.img),'open',(694,357,800,397),.69))
        self.assertIsNone(dv.open_prompt(self.img))
        self.img[367:385,620:638]=dv.T['key'][:,:,None]
        self.assertEqual(dv.open_prompt(self.img),'open')
        self.img[366:385,710:743]=0
        self.assertIsNone(dv.open_prompt(self.img))

    def test_hotel_entry_chest_and_hourglass(self):
        import hotel,hotel_chest,hotel_entry
        g=self.img[:,:,0]
        with (patch('hotel_entry.dv.navigation',return_value='world'),
              patch('hotel.room',return_value='lobby'),patch('hotel.score',return_value=.94),
              patch('daily_vision.prompt',return_value=False)):
            for key,ok in [('G',True),('F',False)]:
                self.v.words.return_value=[(key,632,375),('希尔伯特旅馆',748,375)]
                self.assertEqual(bool(hotel_entry.interaction(self.img,self.v)),ok)
                self.assertEqual(hotel.room_objective(g,self.v,self.img)=='start',ok)
                self.v.words.return_value=[(key,632,375),('住宿激励',733,375)]
                self.assertEqual(hotel_chest.chest_prompt(self.v,self.img),ok)

    def test_checkout_requires_two_consecutive_matching_badges(self):
        from hotel import Checkout
        checkout=Checkout()
        with patch('hotel.chest_prompt',return_value=False):
            for key,expected in [('G',''),('F',''),('G',''),('G','F')]:
                self.v.words.return_value=[(key,632,375),('退房离店',718,375)]
                self.assertEqual(checkout.approach(self.v,self.img).action,expected)

    def test_coffee_and_vine_reject_wrong_or_ambiguous_key(self):
        from affairs import interaction_key
        g=self.img[:,:,0]
        for keys,ok in [('G',True),('F',False),('GF',False),('',False)]:
            self.v.words.return_value=[(k,632,375) for k in keys]
            self.assertEqual(interaction_key(g,self.v),ok)


class Storage(KeyBase):
    def test_init_applies_defaults_and_keeps_fixed_mappings(self):
        kb=KeyBindings(None,self.folder)
        for action,key in DEFAULTS.items():
            scan,vk=CATALOG[key]
            self.assertEqual(actions.SCANS[action],scan)
            self.assertEqual(actions.VIRTUAL[action],vk)
        self.assertEqual(actions.SCANS['walk'],0x11)
        self.assertEqual(actions.VIRTUAL['left'],ord('A'))
        self.assertEqual(actions.VIRTUAL['menu'],0x1B)
        self.assertEqual(kb.path,self.folder/FILE)

    def test_change_saves_atomically_updates_actions_and_reloads(self):
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.set_binding('F','G'),'G')
        self.assertEqual(kb.set_binding('todo','F3'),'F3')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertEqual(actions.VIRTUAL['todo'],CATALOG['F3'][1])
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['F'],'G')
        self.assertEqual(saved['todo'],'F3')
        self.assertFalse((self.folder/(FILE+'.tmp')).exists())
        reloaded=KeyBindings(None,self.folder)
        self.assertEqual(reloaded.bindings['F'],'G')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])

    def test_invalid_change_and_write_failure_leave_state_untouched(self):
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.set_binding('F','G'),'G')
        before=dict(kb.bindings)
        scans=dict(actions.SCANS)
        for action,key in (('F','Q'),('F','W'),('F','F8'),('nope','G')):
            with self.assertRaises(ValueError):
                kb.set_binding(action,key)
        self.assertEqual(kb.bindings,before)
        with patch('key_bindings.atomic_write_text',side_effect=OSError('disk')):
            self.assertFalse(kb.set_binding('F','H'))
        self.assertEqual(kb.bindings,before)
        self.assertEqual(actions.SCANS,scans)
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['F'],'G')

    def test_corrupt_and_invalid_file_falls_back_without_overwriting(self):
        path=self.folder/FILE
        path.write_text('{broken',encoding='utf8')
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.bindings,DEFAULTS)
        self.assertEqual(path.read_text(encoding='utf8'),'{broken')
        path.write_text(json.dumps({'F':'G','settings_prev':'Z','settings_next':'G',
                                    'todo':'F8','dodge':'W','hotel_card':3}),
                        encoding='utf8')
        raw=path.read_text(encoding='utf8')
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(kb.bindings['settings_prev'],'Z')
        self.assertEqual(kb.bindings['settings_next'],'E')
        self.assertEqual(kb.bindings['todo'],'F2')
        self.assertEqual(kb.bindings['dodge'],'Shift')
        self.assertEqual(kb.bindings['hotel_card'],'2')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertEqual(path.read_text(encoding='utf8'),raw)

    def test_missing_folder_and_directory_path_are_safe(self):
        missing=KeyBindings(None,self.folder/'new')
        self.assertEqual(missing.bindings,DEFAULTS)
        (self.folder/FILE).mkdir()
        blocked=KeyBindings(None,self.folder)
        self.assertEqual(blocked.bindings,DEFAULTS)
        self.assertEqual(read_bindings(self.folder/FILE),DEFAULTS)


class Page(KeyBase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_page_shows_hint_and_bindings_and_rejects_duplicate(self):
        from PySide6.QtWidgets import QWidget
        kb=KeyBindings(None,self.folder)
        page=kb.page
        self.assertIsInstance(page,QWidget)
        self.assertIn('游戏键位须一致',kb.hint_label.text())
        self.assertEqual(set(kb.combos),set(ACTIONS))
        combo=kb.combos['F']
        combo.setCurrentIndex(OPTIONS.index('G'))
        self.qt.processEvents()
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertIn('已保存',kb.status_label.text())
        combo.setCurrentIndex(OPTIONS.index('Q'))
        self.qt.processEvents()
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(OPTIONS[combo.currentIndex()],'G')
        self.assertIn('已被',kb.status_label.text())
        kb.reset_button.click()
        self.qt.processEvents()
        self.assertEqual(kb.bindings,DEFAULTS)
        self.assertEqual(OPTIONS[combo.currentIndex()],'F')
        self.assertEqual(actions.SCANS['F'],CATALOG['F'][0])
