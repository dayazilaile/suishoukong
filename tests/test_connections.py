import http.client
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from connections import address_scope, inspect_endpoint, normalize_address, connection_link, parse_connection
from server import RemoteServer


class Controller:
    def windows(self):
        return []


class AddressTests(unittest.TestCase):
    def test_shared_links_carry_identity_without_credentials_and_reject_ambiguous_payloads(self):
        identity = 'f24a1225-9334-4cea-bb47-d10f130dc534'
        link = connection_link('https://example.com:8765', identity)
        self.assertEqual(parse_connection(link), ('https://example.com:8765', identity))
        self.assertNotIn('code=', link)
        for value in (link + '&device=' + identity, link + '&code=12345678',
                      link.replace(identity, 'bad-id'), link.replace('://connect?', '://other?')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_connection(value)

    def test_names_ipv6_scope_and_invalid_endpoint_inputs(self):
        values = {'192.168.2.5': 'http://192.168.2.5:8765',
                  'PC-Office': 'http://pc-office:8765',
                  'https://example.com': 'https://example.com:443',
                  '[fc80::123]:9000': 'http://[fc80::123]:9000',
                  'fe80::123%12': 'http://[fe80::123%2512]:8765'}
        for supplied, expected in values.items():
            self.assertEqual(normalize_address(supplied), expected)
        for value in ('http://user:secret@example.com', 'http://example.com/path', 'file:///etc/passwd',
                      'http://example.com?x=1', 'http://example.com#fragment', '127.0.0.1', 'localhost',
                      '0.0.0.0', '[::]', 'http://example.com:0', 'host\nInjected:1', 'bad_host', '[fc80::1%12]'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_address(value)
        self.assertIn('唯一本地', address_scope('fc80::123'))
        self.assertIn('链路本地', address_scope('fe80::1'))
        self.assertIn('公网', address_scope('2606:4700:4700::1111'))

    def test_service_identity_and_probe_diagnostics(self):
        server = RemoteServer(('127.0.0.1', 0), Controller())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        try:
            result = inspect_endpoint(url, allow_loopback=True)
            self.assertTrue(result['ok'])
            self.assertEqual(result['device']['id'], server.device_id)
            self.assertEqual(inspect_endpoint(url, expected_id='another', allow_loopback=True)['kind'], 'identity')
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            connection.request('POST', '/api/connect', json.dumps({'url': 'file:///invalid'}),
                               {'Content-Type': 'application/json', 'X-Remote-Request': '1'})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())['kind'], 'address')
            connection.close()
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
            connection.request('GET', '/connect.svg?address=https://unrelated.example:443')
            response = connection.getresponse(); response.read()
            self.assertEqual(response.status, 400)
            connection.close()
        finally:
            server.shutdown(); server.server_close(); thread.join()
        # Winsock can report a closed port as a timeout rather than ECONNREFUSED.
        closed = inspect_endpoint(url, allow_loopback=True)
        self.assertFalse(closed['ok'])
        self.assertIn(closed['kind'], ('refused', 'unreachable'))

    def test_invalid_tls_configuration_never_binds_port(self):
        with self.assertRaises(ValueError):
            RemoteServer(('127.0.0.1', 0), Controller(), tls_cert='missing.pem')


@unittest.skipUnless(shutil.which('openssl'), 'OpenSSL CLI unavailable for ephemeral TLS fixture')
class TlsTests(unittest.TestCase):
    def test_https_identity_secure_cookie_origin_and_untrusted_certificate(self):
        with tempfile.TemporaryDirectory() as directory:
            cert, key = Path(directory) / 'cert.pem', Path(directory) / 'key.pem'
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                            '-keyout', str(key), '-out', str(cert), '-days', '1', '-subj', '/CN=localhost',
                            '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost'],
                           check=True, capture_output=True)
            server = RemoteServer(('127.0.0.1', 0), Controller(), tls_cert=str(cert), tls_key=str(key))
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                context = ssl.create_default_context(cafile=str(cert))
                connection = http.client.HTTPSConnection('127.0.0.1', server.server_port, context=context, timeout=3)
                connection.request('GET', '/.well-known/suishoukong')
                response = connection.getresponse()
                self.assertEqual(json.loads(response.read())['scheme'], 'https')
                connection.close()
                for scheme, expected in [('http', 403), ('https', 200)]:
                    connection = http.client.HTTPSConnection('127.0.0.1', server.server_port, context=context, timeout=3)
                    connection.request('POST', '/api/pair', json.dumps({'code': server.code}),
                                       {'Content-Type': 'application/json', 'X-Remote-Request': '1',
                                        'Origin': f'{scheme}://127.0.0.1:{server.server_port}'})
                    response = connection.getresponse(); response.read()
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertIn('Secure', response.getheader('Set-Cookie'))
                    connection.close()
                result = inspect_endpoint(f'https://127.0.0.1:{server.server_port}', allow_loopback=True)
                self.assertFalse(result['ok'])
                self.assertEqual(result['kind'], 'tls')
            finally:
                server.shutdown(); server.server_close(); thread.join()
