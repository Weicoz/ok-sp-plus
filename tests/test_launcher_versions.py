import contextlib
import io
import os
import unittest
from unittest.mock import patch

import launcher_versions as lv
import update_ui as ui


class LauncherBridge(unittest.TestCase):
    def test_gui_hints_are_one_use_and_isolated_from_task_runs(self):
        env = dict(OKSP_LAUNCHER_VIEW='version', OKSP_LAUNCHER_METHOD='AUTO_UPDATE',
                   OKSP_LAUNCHER_VERSION='v0.2.27', OKSP_OPEN_UPDATES='1')
        for packaged, request in ((False, None), (True, object()), (True, None)):
            with patch.dict(os.environ, env):
                want = ('version', 'v0.2.27', 'AUTO_UPDATE') if packaged and not request else ('', '', '')
                self.assertEqual(ui.take_launcher_request(packaged, request), want)
                self.assertEqual(ui.take_launcher_request(True, None), ('', '', ''))
        with patch.dict(os.environ, dict(env, OKSP_LAUNCHER_VIEW='profiles')):
            self.assertEqual(ui.take_launcher_request(True, None), ('profiles', '', 'AUTO_UPDATE'))
        with patch.dict(os.environ, {'OKSP_OPEN_UPDATES':'1'}, clear=True):
            self.assertEqual(ui.take_launcher_request(True, None), ('updates', '', ''))

    def test_protocol_never_includes_network_messages_or_notes(self):
        def versions(preview, timeout, cancel):
            print('private source message')
            return [dict(version='v0.2.29',notes='not public'), dict(version='v0.2.29'),
                    None, dict(version='../version'), dict(version='v0.2.31.dev2'),
                    dict(version='v0.2.32',prerelease=True)]

        with (patch.object(ui.pyappify, 'is_package_install', return_value=True),
              patch.object(ui.update_sources, 'versions', side_effect=versions)):
            for mode, data in [('stable','["v0.2.29"]'), ('preview','["v0.2.29","v0.2.31.dev2","v0.2.32"]')]:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(lv.main([mode]), 0)
                    self.assertEqual(out.getvalue().strip(), data)

    def test_helper_handles_unavailable_source_and_source_checkouts(self):
        with (patch.object(ui.pyappify,'is_package_install',return_value=False) as package,
              patch.object(ui.update_sources,'versions',side_effect=ValueError('private')) as versions,
              contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err):
            self.assertEqual(lv.main(['bad']), 2)
            self.assertEqual(lv.main(['stable']), 1)
            versions.assert_not_called()
            package.return_value=True
            self.assertEqual(lv.main(['stable']), 1)
            self.assertEqual(out.getvalue()+err.getvalue(), '')
