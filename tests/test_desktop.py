import http.client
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
                                advertise=False)

    def tearDown(self):
        self.app.stop()
        self.root.destroy()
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
        for widget in self.root.winfo_children():
            widget.destroy()
        self.app = RemoteWindow(self.root, controller_factory=DesktopController, settings_path=self.settings,
                                advertise=False)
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
