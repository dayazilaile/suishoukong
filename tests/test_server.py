import http.client
import json
import threading
import time
import unittest

from controller import ACTIONS, WindowsController
from server import RemoteServer


class Desktop:
    def __init__(self):
        self.calls = []
        self.failure = False

    def windows(self):
        return [{'id': '12345678900', 'title': '演示文稿 <test>', 'active': True}]

    def press(self, action):
        if self.failure:
            raise RuntimeError('Windows 拒绝了按键')
        self.calls.append(action)

    def activate(self, window_id):
        if window_id != '12345678900':
            raise ValueError('窗口已关闭')
        self.calls.append(window_id)


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.desktop = Desktop()
        self.server = RemoteServer(('127.0.0.1', 0), self.desktop)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ''

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, data=None, extra=None, raw=None):
        connection = http.client.HTTPConnection(*self.server.server_address)
        headers = {'Cookie': self.cookie}
        body = raw
        if data is not None or raw is not None:
            headers.update({'Content-Type': 'application/json', 'X-Remote-Request': '1'})
            if raw is None:
                body = json.dumps(data)
        headers.update(extra or {})
        connection.request('GET' if body is None else 'POST', path, body, headers)
        response = connection.getresponse()
        payload = response.read()
        result = (response.status, payload, dict(response.getheaders()))
        connection.close()
        return result

    def pair(self):
        status, _, headers = self.request('/api/pair', {'code': self.server.code})
        self.assertEqual(status, 200)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.cookie = headers['Set-Cookie'].split(';')[0]

    def test_full_control_and_revocation(self):
        self.assertEqual(self.request('/api/windows')[0], 401)
        self.assertEqual(self.request('/api/action', {'action': 'track_next'})[0], 401)
        self.pair()
        self.assertIn('computer', json.loads(self.request('/api/status')[1]))
        windows = json.loads(self.request('/api/windows')[1])['windows']
        self.assertEqual(windows[0]['title'], '演示文稿 <test>')
        for action in ACTIONS:
            self.assertEqual(self.request('/api/action', {'action': action})[0], 200)
        self.assertEqual(self.desktop.calls, list(ACTIONS))
        self.assertEqual(self.request('/api/activate', {'id': windows[0]['id']})[0], 200)
        self.assertEqual(self.desktop.calls[-1], '12345678900')
        self.assertEqual(self.request('/api/logout', {})[0], 200)
        self.assertEqual(self.request('/api/windows')[0], 401)

    def test_pairing_rate_limit(self):
        for _ in range(5):
            self.assertEqual(self.request('/api/pair', {'code': 'wrong'})[0], 403)
        self.assertEqual(self.request('/api/pair', {'code': self.server.code})[0], 429)
        self.assertEqual(self.desktop.calls, [])

    def test_origin_and_header_protection(self):
        for headers in ({'Origin': 'http://evil.example'}, {'X-Remote-Request': ''},
                        {'Content-Type': 'text/plain'}):
            self.assertEqual(self.request('/api/pair', {'code': self.server.code}, headers)[0], 403)
        self.assertEqual(len(self.server.sessions), 0)

    def test_invalid_commands_and_desktop_errors(self):
        self.pair()
        for action in ('shell', [], {}, None):
            self.assertEqual(self.request('/api/action', {'action': action})[0], 400)
        self.assertEqual(self.request('/api/activate', {'id': 'stale'})[0], 409)
        self.assertEqual(self.request('/api/action', raw='broken json')[0], 400)
        self.assertEqual(self.request('/api/action', raw='[]')[0], 400)
        self.assertEqual(self.desktop.calls, [])
        self.desktop.failure = True
        self.assertEqual(self.request('/api/action', {'action': 'page_next'})[0], 409)

    def test_expired_session(self):
        self.pair()
        for session in self.server.sessions.values():
            session['expires'] = time.monotonic() - 1
        self.assertEqual(self.request('/api/windows')[0], 401)

    def test_assets_and_path_traversal(self):
        for path in ('/', '/app.js', '/style.css'):
            status, body, headers = self.request(path)
            self.assertEqual(status, 200)
            self.assertGreater(len(body), 100)
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertEqual(self.request('/../server.py')[0], 404)
        self.assertEqual(self.request('/server.py')[0], 404)


if __name__ == '__main__':
    unittest.main()
