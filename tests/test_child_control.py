"""Offline mock tests for OK-SP Windows child-session configuration.

These tests only simulate the RDP ActiveX controls; they never create a
connection, touch the registry, use credentials, or access the network.
"""
import unittest
from unittest.mock import MagicMock, Mock

from child_desktop import configure_control


_RECORDED = {}


class _RecordingMock(Mock):
    """Mock that also records public attribute assignments."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _RECORDED[id(self)] = {}

    def __setattr__(self, name, value):
        if not name.startswith('_') and id(self) in _RECORDED:
            _RECORDED[id(self)][name] = value
        super().__setattr__(name, value)

    def recorded_assignments(self):
        return _RECORDED.setdefault(id(self), {})


class ChildControlTests(unittest.TestCase):
    def _mocks(self):
        rdp = _RecordingMock()
        advanced = _RecordingMock()
        extended = MagicMock()
        extended.Property = MagicMock()
        extended.Property.__getitem__.return_value = True
        rdp.AdvancedSettings9 = advanced
        rdp.QueryInterface.return_value = extended
        mstsc = Mock()
        mstsc.IMsRdpExtendedSettings = object()
        return rdp, mstsc, advanced, extended

    def _assert_no_forbidden_changes(self, rdp, advanced):
        rdp.Connect.assert_not_called()
        for target in (rdp, advanced):
            for name in target.recorded_assignments():
                lowered = name.lower()
                for word in ('user', 'pass', 'pwd', 'domain', 'credential'):
                    self.assertNotIn(word, lowered)
                self.assertNotEqual(name, 'AuthenticationLevel')

    def test_supported_resolutions_configure_child_session(self):
        for width, height in ((1920, 1080), (1280, 720)):
            with self.subTest(width=width, height=height):
                rdp, mstsc, advanced, extended = self._mocks()
                configure_control(rdp, mstsc, width, height)

                self.assertEqual(rdp.Server, 'localhost')
                self.assertEqual(rdp.DesktopWidth, width)
                self.assertEqual(rdp.DesktopHeight, height)
                self.assertIs(advanced.RedirectDrives, False)
                self.assertIs(advanced.RedirectPrinters, False)
                self.assertIs(advanced.RedirectClipboard, False)

                rdp.QueryInterface.assert_called_once_with(
                    mstsc.IMsRdpExtendedSettings)
                extended.Property.__setitem__.assert_called_once_with(
                    'ConnectToChildSession', True)

                self._assert_no_forbidden_changes(rdp, advanced)

    def test_never_sets_credentials_or_connects(self):
        rdp, mstsc, advanced, extended = self._mocks()
        configure_control(rdp, mstsc, 1920, 1080)

        self._assert_no_forbidden_changes(rdp, advanced)
        self.assertNotIn('AuthenticationLevel',
                         rdp.recorded_assignments())
        self.assertNotIn('AuthenticationLevel',
                         advanced.recorded_assignments())
        extended.Property.__setitem__.assert_any_call(
            'ConnectToChildSession', True)
        for call in extended.Property.__setitem__.call_args_list:
            self.assertNotEqual(call.args, ('AuthenticationLevel', 0))

    def test_child_flag_must_be_acknowledged(self):
        rdp, mstsc, advanced, extended = self._mocks()
        extended.Property.__getitem__.return_value = False
        with self.assertRaises(RuntimeError):
            configure_control(rdp, mstsc, 1280, 720)
        self._assert_no_forbidden_changes(rdp, advanced)

    def test_unsupported_resolution_raises(self):
        for width, height in (
            (1920, 720),
            (1280, 1080),
            (800, 600),
            (1920, 1200),
            (0, 0),
            (-1920, 1080),
        ):
            with self.subTest(width=width, height=height):
                rdp, mstsc, advanced, extended = self._mocks()
                with self.assertRaises(Exception):
                    configure_control(rdp, mstsc, width, height)

    def test_child_session_property_failure_raises(self):
        with self.subTest(case='query_interface_fails'):
            rdp, mstsc, advanced, extended = self._mocks()
            rdp.QueryInterface.side_effect = OSError('interface unavailable')
            with self.assertRaises(Exception):
                configure_control(rdp, mstsc, 1920, 1080)

        with self.subTest(case='property_assignment_fails'):
            rdp, mstsc, advanced, extended = self._mocks()
            extended.Property.__setitem__.side_effect = RuntimeError(
                'property rejected')
            with self.assertRaises(Exception):
                configure_control(rdp, mstsc, 1280, 720)

        with self.subTest(case='query_interface_returns_none'):
            rdp, mstsc, advanced, extended = self._mocks()
            rdp.QueryInterface.return_value = None
            with self.assertRaises(Exception):
                configure_control(rdp, mstsc, 1920, 1080)


if __name__ == '__main__':
    unittest.main()
