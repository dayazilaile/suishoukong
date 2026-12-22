from types import SimpleNamespace as Node
import unittest
from unittest.mock import Mock

from controller import WindowsController


class WindowActionTests(unittest.TestCase):
    def controller(self):
        controller = WindowsController.__new__(WindowsController)
        controller.user32 = Node(PostMessageW=Mock(return_value=1), GetAncestor=Mock(return_value=123), IsWindow=Mock(return_value=1), ShowWindow=Mock())
        controller.windows = lambda: [{'id': '123', 'fingerprint': 'fixture', 'process': 'wpp.exe'}]
        controller.activate = Mock()
        controller._press_keys = Mock()
        controller._focus_window = Mock()
        return controller

    def test_window_state_preserves_identity_and_rejects_unknown_states(self):
        controller = self.controller()
        controller.window_state('123', 'fixture', 'minimize')
        controller.user32.ShowWindow.assert_called_once_with(123, 6)
        for identity, state in [('stale', 'restore'), ('fixture', []), ('fixture', 'terminate')]:
            with self.assertRaises(ValueError):
                controller.window_state('123', identity, state)

    def test_close_is_normal_wm_close_and_checks_identity(self):
        controller = self.controller()
        controller.close_window('123', 'fixture')
        controller.user32.PostMessageW.assert_called_once_with(123, 0x0010, 0, 0)
        with self.assertRaises(ValueError):
            controller.close_window('123', 'stale')
        with self.assertRaises(ValueError):
            controller.close_window('missing', 'fixture')
        self.assertEqual(controller.user32.PostMessageW.call_count, 1)

    def test_wps_tabs_and_office_window_focus(self):
        controller = self.controller()
        controller.switch_tab('123', 'next')
        controller.activate.assert_called_with('123')
        controller._press_keys.assert_called_with((0x11, 0x09))
        controller.switch_tab('123', 'previous')
        controller._press_keys.assert_called_with((0x11, 0x10, 0x09))
        controller.focus_office_window(42)
        controller._focus_window.assert_called_with(123)
