"""Offline local portrait templates, conservative filtering and UI guards."""
import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from combat_profiles import (ACTIONS, FILE, PORTRAIT_SHAPE, CombatProfiles,
                             crop_portrait, normalize_action, similarity)


def frame(seed, noise=0):
    rng=np.random.default_rng(seed)
    small=rng.integers(0,256,(720,1280,3),dtype=np.uint8)
    if noise:
        crop=small[513:556,109:151].astype(np.int16)
        crop=np.clip(crop+noise,0,255).astype(np.uint8)
        small[513:556,109:151]=crop
    return small


class Templates(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.profiles=CombatProfiles(None,self.folder)

    def add(self,name,action,image):
        self.profiles.enabled=True
        return self.profiles.save_template(name,action,image)

    def test_crop_and_invalid_preview_are_safe(self):
        small=frame(1)
        small[513,109]=(10,20,30)
        crop=crop_portrait(small)
        self.assertEqual(crop.shape,PORTRAIT_SHAPE)
        self.assertTrue(np.array_equal(crop,small[513:556,109:151]))
        crop[0,0]=0
        self.assertTrue(np.array_equal(small[513,109],(10,20,30)))
        for bad in (None,np.zeros((720,1280),np.uint8),
                    np.zeros((720,1280,3),np.uint8)[:-1],
                    np.zeros((720,1280,3),np.float32)):
            self.assertIsNone(crop_portrait(bad))
            self.assertIsNone(self.profiles.preview(bad))
        self.assertIsNone(self.profiles.current)
        self.assertFalse((self.folder/FILE).exists())

    def test_default_disabled_returns_original_for_known_portrait(self):
        small=frame(2)
        self.assertFalse(self.profiles.enabled)
        with self.assertRaises(ValueError):
            self.profiles.save_template('甲','guard',None)
        self.add('甲','guard',small)
        self.profiles.enabled=False
        for value in ((True,True),(True,False),(False,True),(False,False)):
            self.assertEqual(self.profiles.filter(small,*value),value)
        self.profiles.enabled=True
        self.assertEqual(self.profiles.filter(small,True,True),(True,False))

    def test_every_action_only_turns_switches_off(self):
        small=frame(3)
        self.add('角色','all',small)
        for action,allowed in (
                ('all',(True,True)),('guard',(True,False)),
                ('dodge',(False,True)),('none',(False,False))):
            self.assertTrue(self.profiles.set_action('角色',action))
            for guard,dodge in ((True,True),(True,False),(False,True),(False,False)):
                self.assertEqual(self.profiles.filter(small,guard,dodge),
                                 (guard and allowed[0],dodge and allowed[1]))

    def test_unknown_or_ambiguous_portrait_keeps_original(self):
        small=frame(4)
        self.add('甲','guard',small)
        other=frame(5)
        for value in ((True,True),(True,False),(False,True),(False,False)):
            self.assertEqual(self.profiles.filter(other,*value),value)
        self.assertEqual(self.profiles.filter(np.zeros((10,10,3),np.uint8),True,True),(True,True))
        # A second nearly identical calibration makes the match ambiguous.
        near=small.copy()
        near[513:556,109:151]=np.clip(
            near[513:556,109:151].astype(np.int16)+1,0,255).astype(np.uint8)
        self.add('乙','dodge',near)
        self.assertLess(1-similarity(crop_portrait(small),crop_portrait(near)),.06)
        self.assertEqual(self.profiles.filter(small,True,True),(True,True))
        self.assertTrue(self.profiles.delete_template('乙'))
        self.assertEqual(self.profiles.filter(small,True,True),(True,False))
        noisy=frame(4,noise=2)
        self.assertEqual(self.profiles.filter(noisy,True,True),(True,False))

    def test_validation_persistence_and_corrupt_fallback(self):
        small=frame(6)
        self.add(' 甲 ','guard',small)
        self.assertFalse((self.folder/FILE).read_bytes().startswith(b'\xff\xd8'))
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['profiles'][0]['name'],'甲')
        self.assertEqual(saved['profiles'][0]['action'],'guard')
        reloaded=CombatProfiles(None,self.folder)
        self.assertTrue(reloaded.enabled)
        self.assertEqual([(p.name,p.action) for p in reloaded.profiles],[('甲','guard')])
        self.assertTrue(np.array_equal(reloaded.profiles[0].image,crop_portrait(small)))
        self.assertEqual(reloaded.filter(small,True,True),(True,False))
        # Re-saving the same name replaces its image/policy in place.
        self.add('甲','none',small)
        self.assertEqual(len(reloaded.profiles),1)
        self.assertEqual([p.name for p in reloaded.profiles],['甲'])
        reloaded.load()
        self.assertEqual(reloaded.profiles[0].action,'none')
        self.assertTrue(reloaded.delete_template('甲'))
        self.assertFalse(reloaded.delete_template('甲'))
        self.assertEqual(CombatProfiles(None,self.folder).profiles,())
        for bad in (('', 'guard', small),('x'*33,'guard',small),
                    ('乙','bad',small),('乙','guard',None),
                    ('乙','guard',np.zeros((3,3,3),np.uint8))):
            with self.assertRaises(ValueError):
                reloaded.save_template(*bad)
        (self.folder/FILE).write_text('{broken',encoding='utf8')
        broken=CombatProfiles(None,self.folder)
        self.assertFalse(broken.enabled)
        self.assertEqual(broken.profiles,())
        for alias,key in (('保留全部','all'),('仅化解','guard'),('仅闪避','dodge'),('二者关闭','none')):
            self.assertEqual(normalize_action(alias),key)
        self.assertEqual(set(ACTIONS),{'all','guard','dodge','none'})
        # Only the small crop is stored, never the full 1280x720 frame.
        raw=(self.folder/FILE).read_text(encoding='utf8')
        self.assertLess(len(raw),20000)
        for path in self.folder.iterdir():
            self.assertLess(path.stat().st_size,20000)

    def test_filter_is_thread_safe_during_updates(self):
        small=frame(7)
        self.add('角色','dodge',small)
        errors=[]
        def reader():
            try:
                for _ in range(40):
                    out=self.profiles.filter(small,False,True)
                    if out[0] is not False:
                        errors.append(('opened guard',out))
                    if not isinstance(out,tuple) or len(out)!=2:
                        errors.append(('shape',out))
            except Exception as exc:
                errors.append(exc)
        def writer():
            try:
                for i in range(8):
                    self.profiles.set_action('角色','guard' if i%2 else 'dodge')
                    self.profiles.save()
            except Exception as exc:
                errors.append(exc)
        threads=[threading.Thread(target=reader) for _ in range(4)]+[threading.Thread(target=writer)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(5)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors,[])


class Page(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.panel=SimpleNamespace(worker=SimpleNamespace(probe=False))
        self.profiles=CombatProfiles(self.panel,self.folder)
        self.page=self.profiles.page

    def texts(self):
        found=[]
        for child in self.page.findChildren(QWidget):
            if hasattr(child,'text') and callable(child.text):
                try:found.append(child.text())
                except Exception:pass
        return ' '.join(found)

    def test_page_defaults_off_and_probe_requests_portrait(self):
        self.assertIsInstance(self.page,QWidget)
        self.assertFalse(self.profiles.enable.isChecked())
        self.assertFalse(self.profiles.enabled)
        self.assertFalse((self.folder/FILE).exists())
        joined=self.texts()
        for word in ('角色识别与战斗方案','默认关闭','不保存完整画面','保留全部',
                     '仅化解','仅闪避','二者关闭','保存模板','不改编队'):
            self.assertIn(word,joined)
        self.profiles.probe_button.click()
        self.assertEqual(self.panel.worker.probe,'portrait')
        self.profiles.enable.setChecked(True)
        self.qt.processEvents()
        self.assertTrue(self.profiles.enabled)
        self.assertTrue((self.folder/FILE).is_file())

    def test_preview_save_and_delete_from_controls(self):
        small=frame(8)
        crop=self.profiles.preview(small)
        self.qt.processEvents()
        self.assertTrue(np.array_equal(crop,crop_portrait(small)))
        self.assertTrue(np.array_equal(self.profiles.current,crop_portrait(small)))
        pixmap=self.profiles.preview_label.pixmap()
        self.assertIsNotNone(pixmap)
        self.assertFalse(pixmap.isNull())
        self.assertTrue(self.profiles.save_button.isEnabled())
        self.profiles.action_buttons['guard'].click()
        self.profiles.name_edit.setText('示例角色')
        self.profiles.save_button.click()
        self.qt.processEvents()
        self.assertEqual([(p.name,p.action) for p in self.profiles.profiles],
                         [('示例角色','guard')])
        self.assertIn('1 个模板',self.profiles.count_label.text())
        self.assertEqual(self.profiles.name_edit.text(),'')
        remove=next(button for button in self.profiles.templates_box.findChildren(
            QPushButton) if button.text()=='删除')
        remove.click()
        self.qt.processEvents()
        self.assertEqual(self.profiles.profiles,())
        self.assertIn('0 个模板',self.profiles.count_label.text())
        self.profiles.preview(np.zeros((3,3,3),np.uint8))
        self.assertTrue(np.array_equal(self.profiles.current,crop_portrait(small)))


if __name__=='__main__':unittest.main()
