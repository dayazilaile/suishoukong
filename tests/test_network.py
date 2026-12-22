import socket
import threading
import unittest
from unittest.mock import patch

from network import Advertiser, addresses, discover, endpoint_url, probe
from server import RemoteServer


class Desktop:
    def windows(self):
        return []


class DiscoveryTests(unittest.TestCase):
    @unittest.skipUnless(socket.has_dualstack_ipv6(), 'IPv6 unavailable')
    def test_ipv6_udp_fallback_verifies_real_ipv6_http_identity(self):
        server = RemoteServer(('::1', 0), Desktop())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        advertiser = Advertiser(server, 0)
        try:
            with patch.object(advertiser, 'advertise_mdns'):
                advertiser.start()
            if advertiser.socket6 is None:
                self.skipTest('IPv6 UDP unavailable')
            devices = discover(timeout=0.25, port=advertiser.port, use_mdns=False)
            found = next(item for item in devices if item['id'] == server.device_id)
            self.assertIn(f'http://[::1]:{server.server_port}', found['urls'])
        finally:
            advertiser.close()
            server.shutdown(); server.server_close(); thread.join()

    def test_multi_adapter_urls_and_ipv6_scope(self):
        adapters = [{'ip': '10.0.0.4', 'scope': ''}, {'ip': '192.168.42.2', 'scope': ''},
                    {'ip': 'fe80::123', 'scope': '12'}]
        with patch('network.interfaces', return_value=adapters):
            self.assertEqual(addresses(9010), ['http://10.0.0.4:9010', 'http://192.168.42.2:9010',
                                              'http://[fe80::123%2512]:9010'])
        self.assertEqual(endpoint_url('2001:db8::1', 8765), 'http://[2001:db8::1]:8765')

    def test_real_udp_discovery_with_http_identity_verification(self):
        server = RemoteServer(('127.0.0.1', 0), Desktop())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        advertiser = Advertiser(server, port)
        # Exercise the UDP protocol independently of multicast availability on CI hosts.
        try:
            with patch.object(advertiser, 'advertise_mdns'):
                advertiser.start()
            devices = discover(timeout=0.3, port=port, use_mdns=False)
            self.assertEqual(len(devices), 1)
            self.assertEqual(devices[0]['id'], server.device_id)
            self.assertIn(f'http://127.0.0.1:{server.server_port}', devices[0]['urls'])
            self.assertFalse(probe(devices[0]['urls'][0], 'another-device'))
            # Neither a malformed request nor a missing nonce yields an announcement.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(0.2)
                for payload in (b'[]', b'not-json', b'{"service":"suishoukong","version":1}'):
                    client.sendto(payload, ('127.0.0.1', port))
                    with self.assertRaises(socket.timeout):
                        client.recvfrom(8192)
        finally:
            advertiser.close()
            server.shutdown()
            server.server_close()
            thread.join()

    @unittest.skipUnless(socket.has_dualstack_ipv6(), 'Dual-stack IPv6 unavailable')
    def test_dual_stack_accepts_ipv4_and_ipv6(self):
        server = RemoteServer(('::', 0), Desktop())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertTrue(probe(f'http://127.0.0.1:{server.server_port}', server.device_id))
            self.assertTrue(probe(f'http://[::1]:{server.server_port}', server.device_id))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
