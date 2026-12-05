import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from server import RemoteServer
from shared_files import SharedFiles


class Controller:
    def __init__(self):
        self.calls = []

    def close_window(self, window_id, fingerprint):
        self.calls.append(('close', window_id, fingerprint))

    def switch_tab(self, window_id, direction):
        self.calls.append(('tab', window_id, direction))


class Presentation:
    def __init__(self, controller):
        self.calls = []

    def call(self, *args):
        self.calls.append(args)
        return {'documents': [], 'selected': None}

    def close(self):
        pass


class NewApiTests(unittest.TestCase):
    def test_stopped_server_does_not_create_office_worker(self):
        server = RemoteServer(('127.0.0.1', 0), Controller(), presentation_factory=Presentation)
        server.server_close()
        with self.assertRaises(RuntimeError):
            _ = server.presentations
        self.assertIsNone(server._presentations)

    def test_authentication_close_tabs_presentations_and_folder_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = Controller()
            server = RemoteServer(('127.0.0.1', 0), controller, presentation_factory=Presentation)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            opened = []
            (Path(directory) / 'deck.pptx').write_text('fixture')
            server.shared_files = SharedFiles(directory, opened.append)
            cookie = ''

            def request(path, data=None):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
                headers = {'Cookie': cookie, 'Content-Type': 'application/json', 'X-Remote-Request': '1'}
                connection.request('POST' if data is not None else 'GET', path,
                                   json.dumps(data) if data is not None else None, headers)
                response = connection.getresponse()
                body = response.read()
                result = response.status, json.loads(body), response.getheader('Set-Cookie')
                connection.close()
                return result

            try:
                self.assertEqual(request('/api/files')[0], 401)
                self.assertEqual(request('/api/presentations')[0], 401)
                self.assertEqual(request('/api/window/close', {'id': '1', 'fingerprint': 'value'})[0], 401)
                status, _, session = request('/api/pair', {'code': server.code})
                self.assertEqual(status, 200)
                cookie = session.split(';')[0]
                self.assertEqual(request('/api/window/close', {'id': '1', 'fingerprint': 'value'})[0], 200)
                self.assertEqual(request('/api/window/tab', {'id': '1', 'direction': 'next'})[0], 200)
                self.assertEqual(controller.calls, [('close', '1', 'value'), ('tab', '1', 'next')])
                self.assertEqual(request('/api/presentations')[0], 200)
                self.assertEqual(request('/api/presentation/select', {'document': 'fixture'})[0], 200)
                self.assertEqual(request('/api/presentation/action', {'document': 'fixture', 'action': 'page_next'})[0], 200)
                self.assertEqual(request('/api/files')[1]['entries'][0]['name'], 'deck.pptx')
                self.assertEqual(request('/api/files/open', {'path': '../outside.txt'})[0], 409)
                self.assertEqual(request('/api/files/open', {'path': 'deck.pptx'})[0], 200)
                self.assertEqual(opened, [str((Path(directory) / 'deck.pptx').resolve())])
                server.set_shared_root(None)
                self.assertFalse(request('/api/files')[1]['configured'])
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
