"""Installed package entry points and icon resources."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
import app
import pyappify


class NativeLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_packaging_uses_avatar(self):
        root=Path(__file__).resolve().parents[1]
        for filename in ('icon.ico','icon.png'):
            self.assertFalse(QIcon(str(root/'icons'/filename)).pixmap(48,48).isNull())
        self.assertIn('icon: "icons/icon.png"',(root/'pyappify.yml').read_text('utf8'))

    def test_package_closes_only_its_native_parent_once(self):
        root=Path(__file__).resolve().parents[1]
        with (patch.object(app,'PACKAGED',True),patch.object(app,'ROOT',root/'data/apps/ok-sp/working'),
              patch.object(pyappify,'is_package_install',return_value=True),
              patch.object(pyappify,'pyappify_executable',None),patch.object(pyappify,'pid',None),
              patch.object(app.psutil,'Process') as process,patch.object(app,'w') as windows,
              patch.object(app.win32process,'GetWindowThreadProcessId',return_value=(1,42)),
              patch.dict(os.environ)):
            windows.error=OSError
            parent=process.return_value.parent.return_value
            parent.pid=42
            parent.exe.return_value=str(root/'ok-sp.exe')
            windows.EnumWindows.side_effect=lambda f,arg:f(7,arg)
            windows.GetWindow.return_value=0
            windows.GetWindowText.return_value='ok-sp 启动器'
            for marker in ('','x','24'):
                os.environ['OKSP_NATIVE_PARENT']=marker
                app.close_startup_launcher()
            windows.EnumWindows.assert_not_called()
            os.environ['OKSP_NATIVE_PARENT']='42'
            app.close_startup_launcher()
            app.close_startup_launcher()
            windows.PostMessage.assert_called_once_with(7,app.win32con.WM_CLOSE,0,0)
