"""Bounded multi-interface discovery using mDNS, IPv4 and link-local IPv6 UDP."""
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeout
import ipaddress
import json
import secrets
import select
import socket
import struct
import threading
import time
from urllib.request import ProxyHandler, build_opener
import uuid

import psutil
from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, ServiceStateChange, Zeroconf
from connections import NoRedirect

SERVICE_TYPE = '_suishoukong._tcp.local.'
DISCOVERY_PORT = 48765
MULTICAST_GROUP = '239.255.77.77'
MULTICAST_GROUP6 = 'ff02::114'


def interfaces():
    result = []
    stats = psutil.net_if_stats()
    for name, entries in psutil.net_if_addrs().items():
        if name in stats and not stats[name].isup:
            continue
        for item in entries:
            if item.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            raw = item.address.split('%')[0]
            address = ipaddress.ip_address(raw)
            if address.is_unspecified or address.is_multicast:
                continue
            result.append({'ip': raw, 'family': item.family, 'interface': name,
                           'broadcast': item.broadcast, 'scope': item.address.partition('%')[2]})
    return result


def interface_index(item):
    scope = item.get('scope', '')
    if scope.isdigit():
        return int(scope)
    try:
        return socket.if_nametoindex(scope or item['interface'])
    except (OSError, ValueError):
        return 0


def endpoint_url(address, port, scope='', scheme='http'):
    parsed = ipaddress.ip_address(address.split('%')[0])
    if parsed.version == 6:
        suffix = '%25' + str(scope) if parsed.is_link_local and scope else ''
        return f'{scheme}://[{parsed}{suffix}]:{port}'
    return f'{scheme}://{parsed}:{port}'


def addresses(port, scheme='http'):
    return [endpoint_url(item['ip'], port, item['scope'], scheme) for item in interfaces()]


class Advertiser:
    def __init__(self, server, port=DISCOVERY_PORT):
        self.server, self.port = server, port
        self.stop_event = threading.Event()
        self.thread = self.thread6 = self.monitor_thread = None
        self.socket = self.socket6 = None
        self.zeroconf = self.info = None
        self.warning = ''
        self.interface_snapshot = []
        self.registered = False
        self.members4, self.members6 = set(), set()

    def start(self):
        for family, attribute, thread_name in [(socket.AF_INET, 'socket', 'thread'), (socket.AF_INET6, 'socket6', 'thread6')]:
            udp = None
            try:
                udp = socket.socket(family, socket.SOCK_DGRAM)
                udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET:
                    udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    udp.bind(('', self.port))
                else:
                    udp.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    udp.bind(('::', self.port))
                if self.port == 0:
                    self.port = udp.getsockname()[1]
                udp.settimeout(0.5)
                setattr(self, attribute, udp)
                thread = threading.Thread(target=self.run, args=(udp,), daemon=True)
                setattr(self, thread_name, thread)
                thread.start()
            except OSError as error:
                if udp:
                    udp.close()
                if family == socket.AF_INET:
                    self.warning = f'IPv4 UDP 发现不可用，可使用其他发现路径或手动地址：{error}'
        self.refresh_interfaces()
        self.advertise_mdns()
        self.monitor_thread = threading.Thread(target=self.monitor, daemon=True)
        self.monitor_thread.start()

    def advertise_mdns(self):
        try:
            local = [item for item in interfaces() if not ipaddress.ip_address(item['ip']).is_loopback]
            self.interface_snapshot = local
            self.zeroconf = Zeroconf(ip_version=IPVersion.All)
            self.info = ServiceInfo(SERVICE_TYPE, f'{self.server.device_id}.{SERVICE_TYPE}',
                                    addresses=[ipaddress.ip_address(item['ip']).packed for item in local],
                                    port=self.server.server_port,
                                    properties={'id': self.server.device_id, 'name': socket.gethostname(),
                                                'version': '1', 'scheme': self.server.scheme},
                                    server=f'suishoukong-{self.server.device_id}.local.')
            self.zeroconf.register_service(self.info, allow_name_change=True)
            self.registered = True
        except (OSError, ValueError) as error:
            self.warning = (self.warning + '\n' if self.warning else '') + f'mDNS 发现暂不可用：{error}'

    def run(self, udp=None):
        udp = udp or self.socket
        while not self.stop_event.is_set():
            try:
                packet, source = udp.recvfrom(1024)
                data = json.loads(packet)
                nonce = data.get('nonce')
                if (data.get('service') == 'suishoukong' and data.get('version') == 1
                        and isinstance(nonce, str) and len(nonce) == 32):
                    udp.sendto(json.dumps({**self.server.identity(), 'nonce': nonce}).encode(), source)
            except (ValueError, AttributeError, UnicodeDecodeError, OSError):
                continue

    def monitor(self):
        # Also runs when either UDP family failed, so mDNS addresses do not become stale.
        while not self.stop_event.wait(10):
            try:
                self.refresh_interfaces()
            except OSError:
                pass

    def refresh_interfaces(self):
        local = [item for item in interfaces() if not ipaddress.ip_address(item['ip']).is_loopback]
        for item in local:
            if item['family'] == socket.AF_INET and self.socket and item['ip'] not in self.members4:
                try:
                    self.socket.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                           socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton(item['ip']))
                    self.members4.add(item['ip'])
                except OSError:
                    pass
            if item['family'] == socket.AF_INET6 and self.socket6:
                index = interface_index(item)
                if index and index not in self.members6:
                    try:
                        self.socket6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP,
                                               socket.inet_pton(socket.AF_INET6, MULTICAST_GROUP6) + struct.pack('@I', index))
                        self.members6.add(index)
                    except OSError:
                        pass
        if local == self.interface_snapshot:
            return
        self.interface_snapshot = local
        if self.zeroconf and self.info and self.registered:
            self.info.addresses = [ipaddress.ip_address(item['ip']).packed for item in local]
            try:
                self.zeroconf.update_service(self.info)
            except (OSError, ValueError):
                pass

    def close(self):
        self.stop_event.set()
        for udp in (self.socket, self.socket6):
            if udp:
                udp.close()
        for thread in (self.thread, self.thread6, self.monitor_thread):
            if thread:
                thread.join(timeout=2)
        if self.zeroconf:
            if self.info and self.registered:
                self.zeroconf.unregister_service(self.info)
            self.zeroconf.close()


def probe(url, expected_id, timeout=1):
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(url + '/.well-known/suishoukong', timeout=timeout) as response:
            raw = response.read(8193)
            if len(raw) > 8192:
                return False
            data = json.loads(raw)
        return (isinstance(data, dict) and data.get('service') == 'suishoukong'
                and data.get('id') == expected_id and data.get('controllable') is True)
    except (OSError, ValueError):
        return False


def discover(timeout=2, port=DISCOVERY_PORT, use_mdns=True):
    nonce = secrets.token_hex(16)
    packet = json.dumps({'service': 'suishoukong', 'version': 1, 'nonce': nonce}).encode()
    found, found_lock = {}, threading.Lock()
    finished = threading.Event()
    zeroconf = browser = None
    sockets = []

    def add_candidate(device_id, name, url):
        with found_lock:
            if finished.is_set() or (len(found) >= 64 and device_id not in found):
                return
            entry = found.setdefault(device_id, {'id': device_id, 'name': name[:100], 'urls': []})
            if url not in entry['urls'] and len(entry['urls']) < 16:
                entry['urls'].append(url)

    def on_mdns(zeroconf, service_type, name, state_change):
        if finished.is_set() or state_change == ServiceStateChange.Removed:
            return
        info = zeroconf.get_service_info(service_type, name, timeout=300)
        if not info:
            return
        try:
            device_id = info.properties.get(b'id', b'').decode()
            uuid.UUID(device_id)
            computer = info.properties.get(b'name', b'computer').decode(errors='replace')
            scheme = 'https' if info.properties.get(b'scheme') == b'https' else 'http'
            for address in info.parsed_scoped_addresses():
                raw, _, scope = address.partition('%')
                add_candidate(device_id, computer, endpoint_url(raw, info.port, scope, scheme))
        except (ValueError, UnicodeError):
            return

    if use_mdns:
        try:
            zeroconf = Zeroconf(ip_version=IPVersion.All)
            browser = ServiceBrowser(zeroconf, SERVICE_TYPE, handlers=[on_mdns])
        except OSError:
            pass
    local = interfaces()
    try:
        for family in (socket.AF_INET, socket.AF_INET6):
            udp = None
            try:
                udp = socket.socket(family, socket.SOCK_DGRAM)
                if family == socket.AF_INET:
                    udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                    udp.bind(('', 0))
                    targets = {'127.0.0.1', MULTICAST_GROUP}
                    for item in local:
                        if item['family'] != socket.AF_INET:
                            continue
                        targets.add(item['ip'])
                        if item['broadcast']:
                            targets.add(item['broadcast'])
                        try:
                            udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(item['ip']))
                            udp.sendto(packet, (MULTICAST_GROUP, port))
                        except OSError:
                            pass
                    for target in targets:
                        try:
                            udp.sendto(packet, (target, port))
                        except OSError:
                            pass
                else:
                    udp.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    udp.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 1)
                    udp.bind(('::', 0))
                    targets = {('::1', port, 0, 0)}
                    for item in local:
                        if item['family'] != socket.AF_INET6:
                            continue
                        index = interface_index(item)
                        if index:
                            targets.add((MULTICAST_GROUP6, port, 0, index))
                        targets.add((item['ip'], port, 0, index))
                    for target in targets:
                        try:
                            udp.sendto(packet, target)
                        except OSError:
                            pass
                sockets.append(udp)
            except OSError:
                if udp:
                    udp.close()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            readable, _, _ = select.select(sockets, [], [], min(0.15, max(0, deadline - time.monotonic()))) if sockets else ([], [], [])
            if not sockets:
                finished.wait(min(0.15, max(0, deadline - time.monotonic())))
            for udp in readable:
                try:
                    raw, source = udp.recvfrom(8192)
                    data = json.loads(raw)
                    if (data.get('nonce') != nonce or data.get('service') != 'suishoukong'
                            or not isinstance(data.get('id'), str) or not 1 <= int(data.get('port', 0)) <= 65535):
                        continue
                    uuid.UUID(data['id'])
                    scheme = 'https' if data.get('scheme') == 'https' else 'http'
                    scope = str(source[3]) if len(source) == 4 and source[3] else ''
                    add_candidate(data['id'], str(data.get('name', '电脑')),
                                  endpoint_url(source[0], int(data['port']), scope, scheme))
                except (OSError, ValueError, AttributeError, TypeError):
                    continue
    finally:
        finished.set()
        for udp in sockets:
            udp.close()
        if browser:
            browser.cancel()
        if zeroconf:
            zeroconf.close()
    # Round-robin candidates prevent a multi-address device from starving others.
    candidates = [(device, device['urls'][index]) for index in range(16)
                  for device in found.values() if index < len(device['urls'])][:128]
    verified = {}
    pool = ThreadPoolExecutor(max_workers=12)
    futures = {pool.submit(probe, url, device['id']): (device, url) for device, url in candidates}
    try:
        for future in as_completed(futures, timeout=3):
            device, url = futures[future]
            if future.result():
                entry = verified.setdefault(device['id'], {**device, 'urls': []})
                entry['urls'].append(url)
    except FuturesTimeout:
        pass
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    for device in verified.values():
        device['urls'].sort(key=lambda url: ('127.0.0.1' in url or '[::1]' in url, '[' in url))
    return list(verified.values())
