"""Unit tests for multi-axis storage and migration."""
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from role_policy import (DEFAULT_AXIS, Policies, clean_axis_name, parse_plan)


class AxisNameTests(unittest.TestCase):
    def test_clean_axis_name(self):
        self.assertEqual(clean_axis_name('  ' + DEFAULT_AXIS + '.json  '), (DEFAULT_AXIS, None))
        self.assertEqual(clean_axis_name('打本A'), ('打本A', None))
        for bad in ('', '   ', 'a/b', 'a:b', 'a?b', '..', 'x' * 40):
            self.assertIsNotNone(clean_axis_name(bad)[1], bad)


class PoliciesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='axis-test-'))
        self.folder = self.tmp / 'automation'
        self.folder.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _legacy(self, script='attack(2)'):
        (self.folder / 'role_policy.json').write_text(
            json.dumps({'version': 3, 'entry': 'switch(4)', 'opener': 4,
                        'roles': {'1509': {'script': script}}}, ensure_ascii=False),
            encoding='utf8')

    def test_legacy_file_migrates_to_default_axis(self):
        self._legacy()
        p = Policies(self.folder)
        self.assertEqual(p.axis_names(), [DEFAULT_AXIS])
        self.assertEqual(p.active_name(), DEFAULT_AXIS)
        self.assertFalse((self.folder / 'role_policy.json').exists())
        self.assertEqual((self.folder / 'axes' / (DEFAULT_AXIS + '.json')).is_file(), True)
        self.assertEqual(p.entry, 'switch(4)')
        self.assertEqual(p.opener, 4)
        self.assertEqual(p.roles['1509']['script'], 'attack(2)')
        plan = p.plan()
        self.assertEqual(plan['axis'], DEFAULT_AXIS)
        self.assertEqual(parse_plan(plan)['axis'], DEFAULT_AXIS)

    def test_multiple_named_axes_and_selection(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('周本'), None)
        self.assertEqual(p.active_name(), '周本')
        self.assertIsNone(p.set_script('1501', 'if_(Q, Q, attack(15))'))
        self.assertTrue(p.save())
        self.assertEqual(p.create('日常'), None)
        self.assertIsNone(p.set_script('1502', 'E, switch(2)'))
        self.assertTrue(p.save())
        self.assertEqual(sorted(p.axis_names()), ['周本', '日常'])
        # The non-active axis is untouched on disk.
        other = json.loads((p.axes_dir / '周本.json').read_text(encoding='utf8'))
        self.assertEqual(other['roles']['1501']['script'], 'if_(Q, Q, attack(15))')
        self.assertEqual(p.select('周本'), None)
        self.assertEqual(p.active_name(), '周本')
        self.assertEqual(p.roles['1501']['script'], 'if_(Q, Q, attack(15))')
        self.assertEqual(p.roles['1502']['script'], '')
        # Switching axes picks up the other script.
        self.assertEqual(p.select('日常'), None)
        self.assertEqual(p.roles['1502']['script'], 'E, switch(2)')

    def test_duplicate_rename_delete(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('A'), None)
        self.assertIsNone(p.set_script('1501', 'attack(3)'))
        self.assertTrue(p.save())
        self.assertEqual(p.duplicate('B'), None)
        b = json.loads((p.axes_dir / 'B.json').read_text(encoding='utf8'))
        self.assertEqual(b['roles']['1501']['script'], 'attack(3)')
        self.assertEqual(p.rename('B', 'C'), None)
        self.assertFalse((p.axes_dir / 'B.json').exists())
        self.assertEqual(p.active_name(), 'C')
        self.assertEqual(p.delete('C'), None)
        self.assertEqual(p.active_name(), 'A')
        self.assertIsNotNone(p.delete(DEFAULT_AXIS))

    def test_windows_case_only_rename_is_a_single_move_and_keeps_active_file(self):
        p=Policies(self.folder)
        self.assertIsNone(p.create('Alpha'))
        self.assertIsNone(p.set_script('1509','E, attack(2)'))
        self.assertTrue(p.save())
        self.assertIsNotNone(p.create('aLpHa'))
        self.assertIsNotNone(p.duplicate('ALPHA'))
        self.assertIsNone(p.rename('Alpha','alpha'))
        self.assertEqual(p.axis_names(),['alpha'])
        self.assertEqual(json.loads(p.active_path.read_text(encoding='utf8')),{'active':'alpha'})
        self.assertEqual(json.loads(p.path.read_text(encoding='utf8'))['name'],'alpha')
        self.assertEqual(Policies(self.folder).roles['1509']['script'],'E, attack(2)')

    def test_forbidden_names_and_save_source_cannot_target_index_or_parent(self):
        p=Policies(self.folder)
        self.assertIsNone(p.create('One'))
        before=p.active_path.read_bytes()
        for bad in ('active','AcTiVe.json','a.json.json','nul','PRN.x','COM1','lpt2.txt','CON ',
                    'active.','..\\wrong','../outside','COM¹','CONOUT$','a.'):
            with self.subTest(name=bad):
                self.assertIsNotNone(p.create(bad))
                self.assertIsNotNone(p.rename('One',bad))
                self.assertIsNotNone(p.duplicate(bad))
                self.assertIsNotNone(p.duplicate('Copy',bad))
                self.assertFalse(p.save(bad))
                self.assertEqual(before,p.active_path.read_bytes())
        self.assertEqual(p.axis_names(),['One'])
        self.assertFalse((self.folder/'outside.json').exists())

    def test_broken_legacy_is_never_removed_or_migrated_to_blank_axis(self):
        legacy=self.folder/'role_policy.json'
        for raw in (b'{',b'{}',b'[]',b'{"roles":[]}',b'{"roles":{"1509":42}}',
                    b'{"roles":{},"opener":99}',b'{"roles":{"1509":{"script":null}}}',b'\xff'):
            with self.subTest(raw=raw):
                legacy.write_bytes(raw)
                p=Policies(self.folder)
                self.assertEqual(legacy.read_bytes(),raw)
                self.assertFalse(p.path.exists())
                self.assertFalse(p.active_path.exists())
                self.assertTrue(p.issue)
                self.assertFalse(p.save())

    def test_failed_index_update_rolls_back_rename_and_preserves_legacy(self):
        import role_policy
        self._legacy()
        original=role_policy._atomic_json
        def fail_index(path,data):
            return path.name!='active.json' and original(path,data)
        with patch.object(role_policy,'_atomic_json',side_effect=fail_index):
            p=Policies(self.folder)
            self.assertTrue((self.folder/'role_policy.json').is_file())
            self.assertTrue(p.rename(DEFAULT_AXIS,'New'))
            self.assertEqual(p.axis_names(),[DEFAULT_AXIS])
            self.assertEqual(json.loads(p.path.read_text(encoding='utf8'))['name'],DEFAULT_AXIS)

    def test_corrupt_manual_edit_blocks_execution_and_save_until_repaired(self):
        self._legacy()
        p=Policies(self.folder)
        before=p.path.read_bytes()
        p.path.write_bytes(b'{')
        self.assertEqual(p.plan()['opener'],0)
        self.assertEqual(p.plan()['entry'],'')
        self.assertEqual(p.plan()['policies']['1509']['script'],'')
        self.assertFalse(p.save())
        self.assertEqual(p.path.read_bytes(),b'{')
        p.path.write_bytes(before)
        self.assertEqual(p.plan()['entry'],'switch(4)')

    def test_invalid_script_remains_visible_never_truncated_to_executable_prefix(self):
        from combo_axis import ComboAxis
        long_script='E'+(' '*399)+'bad'
        self._legacy(long_script)
        p=Policies(self.folder)
        self.assertEqual(p.roles['1509']['script'],long_script)
        task=ComboAxis(('1509',),{'1509':p.roles['1509']['script']})
        self.assertIn('1509',task.errors)
        self.assertNotIn('1509',task.combos)

    def test_delete_selected_updates_index_and_unrelated_axes_are_preserved(self):
        p=Policies(self.folder)
        p.create('First')
        p.create('Other')
        self._legacy()
        p=Policies(self.folder)
        self.assertEqual(p.active_name(),'Other')
        self.assertIsNone(p.delete('Other'))
        self.assertEqual(json.loads(p.active_path.read_text(encoding='utf8'))['active'],DEFAULT_AXIS)
        self.assertEqual(p.name,DEFAULT_AXIS)

    def test_draft_does_not_arm_until_saved_and_default_gets_an_index(self):
        p=Policies(self.folder)
        self.assertIsNone(p.set_script('1502','holdE(1)'))
        self.assertEqual(p.plan()['policies']['1502']['script'],'')
        self.assertTrue(p.save())
        self.assertEqual(json.loads(p.active_path.read_text(encoding='utf8')),{'active':DEFAULT_AXIS})
        p.set_script('1502','holdE(2)')
        self.assertEqual(p.plan()['policies']['1502']['script'],'holdE(1)')
        self.assertTrue(p.save())
        self.assertEqual(p.plan()['policies']['1502']['script'],'holdE(2)')

    def test_dirty_state_ignores_external_edits(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('A'), None)
        self.assertIsNone(p.set_script('1501', 'attack(1)'))
        self.assertTrue(p.dirty)
        (p.axes_dir / 'A.json').write_text(
            json.dumps({'roles': {'1501': {'script': 'attack(9)'}}}), encoding='utf8')
        self.assertFalse(p.reload_if_changed())
        self.assertEqual(p.roles['1501']['script'], 'attack(1)')
        self.assertTrue(p.save())
        self.assertFalse(p.dirty)
        self.assertFalse(p.reload_if_changed())


if __name__ == '__main__':
    unittest.main()
