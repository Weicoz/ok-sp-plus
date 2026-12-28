"""Keep the displayed rotation and draft consistent with combat's saved plan."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QLineEdit, QMessageBox
import i18n
from axis_page import AxisPage
from role_policy import Policies


class AxisPageTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    @staticmethod
    def _close_page(page):
        # Closed top-level editors otherwise keep their language bindings
        # alive when the rest of this Qt test batch changes language.
        page.close()
        page.deleteLater()
        QApplication.sendPostedEvents(page,QEvent.DeferredDelete)

    def _page(self):
        folder=self.enterContext(TemporaryDirectory())
        other=Policies(folder)
        for name,script in (('Alpha','E'),('Beta','Q')):
            self.assertIsNone(other.create(name))
            self.assertIsNone(other.set_script('1509',script))
            self.assertTrue(other.save())
        self.assertIsNone(other.select('Alpha'))
        page=AxisPage(Policies(folder))
        self.addCleanup(self._close_page,page)
        page.policy_watch.stop()
        return page,other

    @staticmethod
    def _edit(widget,text):
        widget.setText(text)
        widget.textEdited.emit(text)

    def test_save_as_rejects_invalid_entry_or_role_instead_of_activating_prefix(self):
        for entry in (True,False):
            with self.subTest(entry=entry):
                page,other=self._page()
                edit,mark=(page.policy_entry,page.policy_entry_mark) if entry else page.policy_rows['1509']
                self._edit(edit,'Q')
                self._edit(edit,'Q(')
                with patch.object(page,'_prompt_name',return_value='Copy') as prompt:
                    page._duplicate_axis()
                    prompt.assert_not_called()
                self.assertEqual((edit.text(),mark.text()),('Q(','!'))
                self.assertEqual(other.axis_names(),['Alpha','Beta'])
                self.assertEqual(other.active_name(),'Alpha')
                plan=page.policies.plan()
                self.assertEqual((plan['entry'],plan['policies']['1509']['script']),('','E'))
                self._edit(edit,'attack')
                page.policy_opener.setCurrentIndex(2)
                with patch.object(page,'_prompt_name',return_value='Copy'):
                    page._duplicate_axis()
                self.assertEqual(other.active_name(),'Copy')
                self.assertEqual(page.axis_select.currentData(),'Copy')
                plan=page.policies.plan()
                self.assertEqual(plan['entry'] if entry else plan['policies']['1509']['script'],'attack')
                self.assertEqual(plan['opener'],2)
                self.assertTrue(other.load('Alpha'))
                self.assertEqual((other.entry,other.roles['1509']['script'],other.opener),('','E',0))

    def test_external_switch_waits_for_save_without_mislabeling_active_script(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        page,other=self._page()
        edit,mark=page.policy_rows['1509']
        self._edit(edit,'attack')
        self.assertIsNone(other.select('Beta'))
        page._poll_policy_file()
        for lang in ('zh_CN','en_US'):
            i18n.set_language(lang)
            self.assertIn('Beta',page.axis_status.text())
            self.assertIn('Alpha',page.axis_status.text())
            if lang=='en_US':self.assertNotRegex(page.axis_status.text(),r'[一-龥]')
            self.assertEqual(page.axis_select.currentData(),'Alpha')
            self.assertEqual(edit.text(),'attack')
            plan=page.policies.plan()
            self.assertEqual((plan['axis'],plan['policies']['1509']['script']),('Alpha','E'))
        page._save_policies()
        self.assertEqual(other.active_name(),'Beta')
        self.assertEqual((page.axis_select.currentData(),edit.text()),('Beta','Q'))
        self.assertEqual(page.policies.plan()['policies']['1509']['script'],'Q')
        self.assertNotIn('Alpha',page.axis_status.text())
        self.assertTrue(other.load('Alpha'))
        self.assertEqual(other.roles['1509']['script'],'attack')

    def test_invalid_first_paste_survives_file_watcher_and_plan_until_reload(self):
        for entry in (True,False):
            with self.subTest(entry=entry):
                page,other=self._page()
                edit,mark=(page.policy_entry,page.policy_entry_mark) if entry else page.policy_rows['1509']
                self._edit(edit,'Q(')
                self.assertIsNone(other.select('Beta'))
                self.assertEqual(page.policies.plan()['axis'],'Alpha')
                page._poll_policy_file()
                self.assertEqual((edit.text(),mark.text()),('Q(','!'))
                self.assertEqual(page.axis_select.currentData(),'Alpha')
                self.assertIsNone(other.select('Alpha'))
                page._poll_policy_file()
                self.assertNotIn('Beta',page.axis_status.text())
                self.assertIsNone(other.select('Beta'))
                page._reload_policies()
                self.assertEqual(page.axis_select.currentData(),'Beta')
                self.assertEqual(page.policy_rows['1509'][0].text(),'Q')
                self.assertEqual((page.policy_entry.text(),mark.text()),('',''))

    def test_plan_can_load_an_external_selection_before_the_timer(self):
        page,other=self._page()
        self.assertIsNone(other.select('Beta'))
        self.assertEqual(page.policies.plan()['axis'],'Beta')
        page._poll_policy_file()
        self.assertEqual(page.axis_select.currentData(),'Beta')
        self.assertEqual(page.policy_rows['1509'][0].text(),'Q')
        self.assertFalse(page.policies.dirty)

    def test_same_name_reload_seen_by_plan_refreshes_the_editor_before_save(self):
        page,other=self._page()
        self.assertIsNone(other.set_script('1509','attack'))
        self.assertTrue(other.save())
        self.assertEqual(page.policies.plan()['policies']['1509']['script'],'attack')
        page._save_policies()
        self.assertEqual(page.policy_rows['1509'][0].text(),'attack')
        self.assertTrue(other.load('Alpha'))
        self.assertEqual(other.roles['1509']['script'],'attack')
        self.assertIsNone(other.set_entry('switch(3)'))
        self.assertTrue(other.save())
        self.assertEqual(page.policies.plan()['entry'],'switch(3)')
        page._poll_policy_file()
        self.assertEqual(page.policy_entry.text(),'switch(3)')

    def test_rename_preserves_rejected_input_and_only_renames_saved_contents(self):
        page,other=self._page()
        edit,mark=page.policy_rows['1509']
        self._edit(edit,'Q')
        self._edit(edit,'Q(')
        with patch.object(page,'_prompt_name',return_value='Renamed'):
            page._rename_axis()
        page._poll_policy_file()
        self.assertEqual(page.axis_select.currentData(),'Renamed')
        self.assertEqual((edit.text(),mark.text()),('Q(','!'))
        self.assertTrue(other.load('Renamed'))
        self.assertEqual(other.roles['1509']['script'],'E')
        self.assertEqual(page.policies.plan()['policies']['1509']['script'],'E')

    def test_switch_during_modal_confirmation_cannot_clear_or_delete_another_axis(self):
        for action in ('_clear_policies','_delete_axis'):
            with self.subTest(action=action):
                page,other=self._page()
                def switch(*_):
                    self.assertIsNone(other.select('Beta'))
                    page._poll_policy_file()
                    return QMessageBox.Yes
                with patch.object(QMessageBox,'question',side_effect=switch):
                    getattr(page,action)()
                self.assertEqual(other.axis_names(),['Alpha','Beta'])
                self.assertEqual(page.axis_select.currentData(),'Beta')
                for name,script in (('Alpha','E'),('Beta','Q')):
                    self.assertTrue(other.load(name))
                    self.assertEqual(other.roles['1509']['script'],script)

    def test_save_as_does_not_copy_an_axis_switched_during_the_name_prompt(self):
        page,other=self._page()
        def switch(*_):
            self.assertIsNone(other.select('Beta'))
            page._poll_policy_file()
            return 'Copy'
        with patch.object(page,'_prompt_name',side_effect=switch):
            page._duplicate_axis()
        self.assertEqual(other.axis_names(),['Alpha','Beta'])
        self.assertEqual(page.axis_select.currentData(),'Beta')
        self.assertEqual(page.policy_rows['1509'][0].text(),'Q')

    def test_live_language_change_preserves_draft_combo_data_and_selected_file(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('zh_CN')
        with TemporaryDirectory() as folder:
            p=Policies(Path(folder))
            p.create('Alpha')
            p.set_script('1509','E')
            p.save()
            p.create('Other')
            p.select('Alpha')
            page=AxisPage(Policies(folder))
            self.addCleanup(self._close_page,page)
            page.policy_watch.stop()
            page.policy_opener.setCurrentIndex(2)
            edit,mark=page.policy_rows['1509']
            draft='if_(slot(20,ammo),E)'
            edit.setText(draft)
            page._script_edited('1509',draft)
            for language in ('en_US','zh_CN'):
                i18n.set_language(language)
                self.assertEqual(edit.text(),draft)
                self.assertEqual(page.axis_select.currentData(),'Alpha')
                self.assertEqual(page.policy_opener.currentData(),2)
                self.assertEqual(page.policies.plan()['policies']['1509']['script'],'E')
                self.assertIn('lance',mark.toolTip())
                if language=='en_US':
                    for typ in (QLabel,QPushButton,QLineEdit):
                        for widget in page.findChildren(typ):
                            text=widget.text()+' '+widget.toolTip()
                            if typ==QLineEdit:text+=' '+widget.placeholderText()
                            self.assertNotRegex(text,r'[一-龥]')
                else:self.assertIn('资源槽',mark.toolTip())
            edit.setText('if_(slot(20,lance),E)')
            page._script_edited('1509',edit.text())
            page._save_policies()
            self.assertEqual(Policies(folder).roles['1509']['script'],edit.text())
            self.assertEqual(Policies(folder).opener,2)
            self.assertEqual(Policies(folder).name,'Alpha')
