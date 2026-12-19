import http.client
import gc
import json
from pathlib import Path
import socket
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from app_version import VERSION
from desktop import RemoteWindow, validate_port


class DesktopController:
    def windows(self):
        return [{'id': '1', 'title': 'Fixture presentation', 'active': True}]

    def press(self, action):
        pass


class PortTests(unittest.TestCase):
    def test_supported_ports(self):
        self.assertEqual(validate_port('8765'), 8765)
        for value in ('', 'invalid', 0, 65536):
            with self.assertRaises(ValueError):
                validate_port(value)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest('Desktop tests require a display')
        self.root.withdraw()
        self.directory = tempfile.TemporaryDirectory()
        self.settings = Path(self.directory.name) / 'settings.json'
        self.app = RemoteWindow(self.root, controller_factory=DesktopController, settings_path=self.settings,
                                advertise=False, tray_factory=None)

    def tearDown(self):
        self.app.dispose()
        # Each case owns a Tk interpreter. Reclaim it on its creating thread,
        # before a later network worker can trigger cyclic garbage collection.
        self.app = None
        self.root = None
        gc.collect()
        self.directory.cleanup()

    def test_start_pair_stop_restart_and_saved_port(self):
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        self.app.port_text.set(str(port))
        self.app.start()
        self.assertIn('随手控', self.root.title())
        self.assertIn(VERSION, self.root.title())
        self.assertEqual(len(self.app.pair_code.get()), 8)
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        connection.request('POST', '/api/pair', json.dumps({'code': self.app.pair_code.get()}),
                           {'Content-Type': 'application/json', 'X-Remote-Request': '1'})
        response = connection.getresponse()
        response.read()
        self.assertEqual(response.status, 200)
        connection.close()
        self.app.stop()
        self.assertIsNone(self.app.server)
        self.app.start()
        self.assertEqual(self.app.server.server_port, port)
        self.app.stop()
        self.assertEqual(json.loads(self.settings.read_text())['port'], port)
        self.app.dispose()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = RemoteWindow(self.root, controller_factory=DesktopController, settings_path=self.settings,
                                advertise=False, tray_factory=None)
        self.assertEqual(self.app.port_text.get(), str(port))

    def test_invalid_port_has_visible_error(self):
        self.app.port_text.set('invalid')
        with patch('tkinter.messagebox.showerror') as error:
            self.app.start_button.invoke()
        self.assertIsNone(self.app.server)
        error.assert_called_once()

    def test_occupied_port_keeps_existing_listener(self):
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', 0))
            occupied.listen()
            self.app.port_text.set(str(occupied.getsockname()[1]))
            with patch('tkinter.messagebox.showerror') as error:
                self.app.start_button.invoke()
            self.assertIsNone(self.app.server)
            error.assert_called_once()

    def test_optional_bluetooth_failure_preserves_network_service_and_settings(self):
        class Unavailable:
            def __init__(self, server):
                pass
            def start(self):
                raise OSError('No radio')
            def close(self):
                pass
        self.app.bluetooth_factory = Unavailable
        self.app.bluetooth_enabled.set(True)
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        self.app.port_text.set(str(port))
        self.app.start()
        self.assertIsNotNone(self.app.server)
        self.assertIn('不可用', self.app.bluetooth_status)
        self.assertTrue(json.loads(self.settings.read_text())['bluetooth'])
        self.app.stop()

class FakeTray:
    def __init__(self, callback, version):
        self.callback = callback
        self.stopped = False

    def start(self):
        return True

    def stop(self):
        self.stopped = True


class TrayBehaviorTests(unittest.TestCase):
    def test_close_hides_and_keeps_service_alive(self):
        import time
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('Desktop tests require a display')
        with tempfile.TemporaryDirectory() as directory:
            with patch('desktop.sys.platform', 'win32'):
                app = RemoteWindow(root, controller_factory=DesktopController,
                                   settings_path=Path(directory) / 'settings.json',
                                   advertise=False, tray_factory=FakeTray)
            try:
                with socket.socket() as candidate:
                    candidate.bind(('127.0.0.1', 0))
                    port = candidate.getsockname()[1]
                app.port_text.set(str(port))
                app.start()
                root.update()
                app.close()
                self.assertEqual(root.state(), 'withdrawn')
                self.assertIsNotNone(app.server)
                connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                connection.request('GET', '/.well-known/suishoukong')
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 200)
                connection.close()
                app.tray.callback('show')
                deadline = time.monotonic() + 2
                while root.state() == 'withdrawn' and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                self.assertNotEqual(root.state(), 'withdrawn')
            finally:
                app.dispose()
            self.assertTrue(app.tray.stopped)
            app = None
            root = None
            gc.collect()
