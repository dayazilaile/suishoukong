import ctypes
import http.client
import json
import threading
import unittest
from unittest.mock import Mock, patch

from bluetooth_link import api_request
from controller import WindowsController
from server import RemoteServer


class InputTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.events = []
        def send(count, events, size):
            self.events.append([{'type': e.type, 'key': e.ki.wVk, 'scan': e.ki.wScan,
                                 'flags': e.ki.dwFlags if e.type else e.mi.dwFlags,
                                 'dx': e.mi.dx, 'dy': e.mi.dy, 'wheel': e.mi.mouseData} for e in events])
            return count
        self.api.SendInput.side_effect = send
        with patch('controller.sys.platform', 'win32'), patch.object(ctypes, 'WinDLL', return_value=self.api, create=True), \
                patch.object(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE, create=True):
            self.controller = WindowsController()

    def test_unicode_surrogates_relative_motion_scroll_and_shortcuts(self):
        self.controller.input({'kind': 'text', 'text': '中😃'})
        events = self.events[-1]
        self.assertEqual([e['scan'] for e in events[::2]], [0x4e2d, 0xd83d, 0xde03])
        self.assertEqual([e['flags'] for e in events], [4, 6, 4, 6, 4, 6])
        self.controller.input({'kind': 'move', 'dx': 12, 'dy': -8})
        self.assertEqual((self.events[-1][0]['type'], self.events[-1][0]['dx'], self.events[-1][0]['dy']), (0, 12, -8))
        self.controller.input({'kind': 'scroll', 'steps': -2})
        self.assertEqual(self.events[-1][0]['wheel'], (-240) & 0xffffffff)
        self.controller.input({'kind': 'key', 'key': 'copy'})
        self.assertEqual([e['key'] for e in self.events[-1]], [0x11, 0x43, 0x43, 0x11])

    def test_rejected_input_has_no_effect_and_partial_click_releases_buttons(self):
        for data in ({'kind': 'move', 'dx': True, 'dy': 0}, {'kind': 'move', 'dx': 501, 'dy': 0},
                     {'kind': 'text', 'text': 'x' * 2001}, {'kind': 'text', 'text': '\0'},
                     {'kind': 'text', 'text': '\ud800'}, {'kind': 'key', 'key': 'shell'},
                     {'kind': 'click', 'button': 'invalid'}, {'kind': 'scroll', 'steps': 13}):
            with self.subTest(data=str(data)[:70]), self.assertRaises(ValueError):
                self.controller.input(data)
        self.assertEqual(self.events, [])
        self.api.SendInput.side_effect = lambda count, events, size: 1
        with self.assertRaises(RuntimeError):
            self.controller.input({'kind': 'click', 'button': 'double'})
        self.assertEqual(self.api.SendInput.call_count, 2)
        releases = self.api.SendInput.call_args.args[1]
        self.assertEqual([e.mi.dwFlags for e in releases], [4, 16])


class Controller:
    def __init__(self):
        self.calls = []
    def input(self, data):
        self.calls.append(data)


class InputApiTests(unittest.TestCase):
    def test_busy_desktop_does_not_queue_late_pointer_input(self):
        controller = Controller()
        server = RemoteServer(('127.0.0.1', 0), controller)
        try:
            _, cookie = api_request(server, 'peer', {'method': 'POST', 'path': '/api/pair', 'body': {'code': server.code}})
            server.desktop_lock.acquire()
            try:
                result, _ = api_request(server, 'peer', {'method': 'POST', 'path': '/api/input',
                                                       'body': {'kind': 'move', 'dx': 20, 'dy': 0}}, cookie)
            finally:
                server.desktop_lock.release()
            self.assertEqual(result['status'], 409)
            self.assertEqual(controller.calls, [])
        finally:
            server.server_close()

    def test_logout_revokes_input_already_waiting_for_the_desktop_lock(self):
        from server import Handler
        controller = Controller()
        server = RemoteServer(('127.0.0.1', 0), controller)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        cookie = ''
        def request(path, data):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=4)
            connection.request('POST', path, json.dumps(data), {'Content-Type': 'application/json',
                               'X-Remote-Request': '1', 'Cookie': cookie})
            response = connection.getresponse(); response.read(); status = response.status
            session = response.getheader('Set-Cookie'); connection.close()
            return status, session
        try:
            status, session = request('/api/pair', {'code': server.code})
            self.assertEqual(status, 200); cookie = session.split(';')[0]
            authenticated = threading.Event()
            original = Handler.session
            def observed(handler):
                result = original(handler)
                if handler.path == '/api/input': authenticated.set()
                return result
            result = []
            with patch.object(Handler, 'session', observed):
                server.desktop_lock.acquire()
                queued = threading.Thread(target=lambda: result.append(request('/api/input', {'kind': 'key', 'key': 'enter'})[0]))
                queued.start()
                try:
                    self.assertTrue(authenticated.wait(2))
                    self.assertEqual(request('/api/logout', {})[0], 200)
                finally:
                    server.desktop_lock.release()
                queued.join(timeout=3)
            self.assertEqual(result, [401])
            self.assertEqual(controller.calls, [])
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_network_and_bluetooth_share_authentication_and_host_permission(self):
        controller = Controller()
        server = RemoteServer(('127.0.0.1', 0), controller, allow_input=False)
        try:
            request = {'method': 'POST', 'path': '/api/input', 'body': {'kind': 'key', 'key': 'enter'}}
            self.assertEqual(api_request(server, 'peer', request)[0]['status'], 401)
            result, cookie = api_request(server, 'peer', {'method': 'POST', 'path': '/api/pair', 'body': {'code': server.code}})
            self.assertEqual(result['status'], 200)
            self.assertEqual(api_request(server, 'peer', request, cookie)[0]['status'], 409)
            self.assertEqual(controller.calls, [])
            server.allow_input = True
            self.assertEqual(api_request(server, 'peer', request, cookie)[0]['status'], 200)
            self.assertEqual(controller.calls, [request['body']])
        finally:
            server.server_close()
