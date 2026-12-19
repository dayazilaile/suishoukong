import ctypes
import json
import socket
import threading
import unittest

from bluetooth_link import BthAddress, BluetoothLink, MAX_LINE, QuerySet, api_request
from server import RemoteServer


class Controller:
    def __init__(self):
        self.actions = []

    def windows(self):
        return [{'id': '1', 'title': '演示窗口', 'active': True}]

    def press(self, action):
        self.actions.append(action)


class BluetoothProtocolTests(unittest.TestCase):
    def setUp(self):
        self.controller = Controller()
        self.server = RemoteServer(('127.0.0.1', 0), self.controller)

    def tearDown(self):
        self.server.server_close()

    def test_existing_authentication_allowlist_logout_and_pairing_limits(self):
        def request(method, path, body=None, cookie=''):
            return api_request(self.server, '00:11:22:33:44:55',
                               {'method': method, 'path': path, 'body': body or {}}, cookie)
        self.assertEqual(request('POST', '/api/action', {'action': 'track_next'})[0]['status'], 401)
        identity, _ = request('GET', '/.well-known/suishoukong')
        self.assertEqual(identity['data']['id'], self.server.device_id)
        result, cookie = request('POST', '/api/pair', {'code': self.server.code})
        self.assertEqual(result['status'], 200)
        self.assertNotIn('remote_session', json.dumps(result))
        self.assertEqual(request('POST', '/api/action', {'action': 'track_next'}, cookie)[0]['status'], 200)
        self.assertEqual(self.controller.actions, ['track_next'])
        self.assertEqual(request('GET', '/api/windows', cookie=cookie)[0]['data']['windows'][0]['title'], '演示窗口')
        for path in ('/api/connect', '/api/files/open', '/api/action\r\nInjected: yes', 'https://example.com'):
            self.assertEqual(request('POST', path, cookie=cookie)[0]['status'], 400)
        request('POST', '/api/logout', cookie=cookie)
        self.assertEqual(request('GET', '/api/windows', cookie=cookie)[0]['status'], 401)
        for _ in range(4):
            self.assertEqual(request('POST', '/api/pair', {'code': 'wrong'})[0]['status'], 403)
        self.assertEqual(request('POST', '/api/pair', {'code': self.server.code})[0]['status'], 429)

    def test_json_line_framing_and_oversize_close_on_real_stream(self):
        client, remote = socket.socketpair()
        client.settimeout(3)
        link = BluetoothLink(self.server)
        link.slots.acquire()
        link.clients.add(remote)
        thread = threading.Thread(target=link.serve_client, args=(remote, 'peer'), daemon=True)
        thread.start()
        try:
            incoming = client.makefile('rb')
            client.sendall(b'[]\n' + json.dumps({'method': 'GET', 'path': '/api/windows'}).encode() + b'\n')
            self.assertEqual(json.loads(incoming.readline())['status'], 400)
            self.assertEqual(json.loads(incoming.readline())['status'], 401)
            client.sendall(b'x' * (MAX_LINE + 1) + b'\n')
            self.assertEqual(incoming.readline(), b'')
            incoming.close()
        finally:
            client.close(); link.close(); thread.join(timeout=3)
        self.assertFalse(thread.is_alive())

    def test_stopped_service_and_native_structure_layout(self):
        self.server.server_close()
        result, _ = api_request(self.server, 'peer', {'method': 'GET', 'path': '/api/status'})
        self.assertEqual(result['status'], 409)
        self.assertEqual(ctypes.sizeof(BthAddress), 30)
        self.assertEqual(ctypes.sizeof(QuerySet), 120 if ctypes.sizeof(ctypes.c_void_p) == 8 else 60)
