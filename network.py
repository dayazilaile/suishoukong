"""Interface-aware LAN discovery over mDNS and UDP, without subnet port scanning."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import ipaddress
import json
import secrets
import socket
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


def interfaces():
    result = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name in stats and not stats[name].isup:
            continue
        for item in addresses:
            if item.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            raw = item.address.split('%')[0]
            address = ipaddress.ip_address(raw)
            if address.is_unspecified or address.is_multicast:
                continue
            result.append({'ip': raw, 'family': item.family, 'interface': name,
                           'broadcast': item.broadcast, 'scope': item.address.partition('%')[2]})
    return result


def endpoint_url(address, port, scope='', scheme='http'):
    parsed = ipaddress.ip_address(address)
    if parsed.version == 6:
        suffix = '%25' + scope if parsed.is_link_local and scope else ''
        return f'{scheme}://[{address}{suffix}]:{port}'
    return f'{scheme}://{address}:{port}'


def addresses(port, scheme='http'):
    return [endpoint_url(item['ip'], port, item['scope'], scheme) for item in interfaces()]


class Advertiser:
    def __init__(self, server, port=DISCOVERY_PORT):
        self.server = server
        self.port = port
        self.stop_event = threading.Event()
        self.thread = None
        self.socket = None
        self.zeroconf = None
        self.info = None
        self.warning = ''
        self.interface_snapshot = []
        self.registered = False

    def start(self):
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            udp.bind(('', self.port))
            for item in interfaces():
                if item['family'] == socket.AF_INET:
                    try:
                        udp.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                       socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton(item['ip']))
                    except OSError:
                        pass
        except OSError as error:
            udp.close()
            self.warning = f'UDP 发现暂不可用，正在使用 mDNS：{error}'
            self.advertise_mdns()
            return
        udp.settimeout(0.5)
        self.socket = udp
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        self.advertise_mdns()

    def advertise_mdns(self):
        try:
            local = [item for item in interfaces() if not ipaddress.ip_address(item['ip']).is_loopback]
            self.interface_snapshot = local
            self.zeroconf = Zeroconf(ip_version=IPVersion.All)
            self.info = ServiceInfo(SERVICE_TYPE, f'{self.server.device_id}.{SERVICE_TYPE}',
                                    addresses=[ipaddress.ip_address(item['ip']).packed for item in local],
                                    port=self.server.server_port,
                                    properties={'id': self.server.device_id, 'name': socket.gethostname(), 'version': '1',
                                                'scheme': self.server.scheme},
                                    server=f'suishoukong-{self.server.device_id}.local.')
            self.zeroconf.register_service(self.info, allow_name_change=True)
            self.registered = True
        except (OSError, ValueError) as error:
            self.warning = (self.warning + '\n' if self.warning else '') + f'mDNS 发现暂不可用：{error}'

    def run(self):
        last_refresh = time.monotonic()
        while not self.stop_event.is_set():
            if time.monotonic() - last_refresh > 15:
                self.refresh_interfaces()
                last_refresh = time.monotonic()
            try:
                packet, source = self.socket.recvfrom(1024)
                data = json.loads(packet)
                nonce = data.get('nonce')
                if (data.get('service') == 'suishoukong' and data.get('version') == 1
                        and isinstance(nonce, str) and len(nonce) == 32):
                    reply = {**self.server.identity(), 'nonce': nonce}
                    self.socket.sendto(json.dumps(reply).encode(), source)
            except (ValueError, AttributeError, UnicodeDecodeError, OSError):
                continue

    def refresh_interfaces(self):
        local = [item for item in interfaces() if not ipaddress.ip_address(item['ip']).is_loopback]
        if local == self.interface_snapshot:
            return
        for item in local:
            if item not in self.interface_snapshot and item['family'] == socket.AF_INET:
                try:
                    self.socket.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                           socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton(item['ip']))
                except OSError:
                    pass
        self.interface_snapshot = local
        if self.zeroconf and self.info:
            self.info.addresses = [ipaddress.ip_address(item['ip']).packed for item in local]
            try:
                self.zeroconf.update_service(self.info)
            except OSError:
                pass

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)
        if self.socket:
            self.socket.close()
        if self.zeroconf:
            if self.info and self.registered:
                self.zeroconf.unregister_service(self.info)
            self.zeroconf.close()


def probe(url, expected_id, timeout=1):
    """Verify the service identity before presenting a connection candidate."""
    try:
        # LAN traffic must stay on the local network, including on proxy-configured PCs.
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(url + '/.well-known/suishoukong', timeout=timeout) as response:
            data = json.loads(response.read(8192))
        return isinstance(data, dict) and data.get('service') == 'suishoukong' and data.get('id') == expected_id
    except (OSError, ValueError):
        return False


def discover(timeout=2, port=DISCOVERY_PORT, use_mdns=True):
    nonce = secrets.token_hex(16)
    packet = json.dumps({'service': 'suishoukong', 'version': 1, 'nonce': nonce}).encode()
    found = {}
    found_lock = threading.Lock()
    zeroconf = None
    browser = None

    def add_candidate(device_id, name, url):
        with found_lock:
            if len(found) >= 64 and device_id not in found:
                return
            entry = found.setdefault(device_id, {'id': device_id, 'name': name[:100], 'urls': []})
            if url not in entry['urls'] and len(entry['urls']) < 16:
                entry['urls'].append(url)

    def on_mdns(zeroconf, service_type, name, state_change):
        if state_change == ServiceStateChange.Removed:
            return
        info = zeroconf.get_service_info(service_type, name, timeout=500)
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
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    udp.settimeout(0.15)
    udp.bind(('', 0))
    try:
        targets = {'127.0.0.1', MULTICAST_GROUP}
        for item in interfaces():
            if item['family'] == socket.AF_INET:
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
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(found) < 64:
            try:
                raw, source = udp.recvfrom(8192)
                data = json.loads(raw)
                if (data.get('nonce') != nonce or data.get('service') != 'suishoukong'
                        or not isinstance(data.get('id'), str) or not 1 <= int(data.get('port', 0)) <= 65535):
                    continue
                uuid.UUID(data['id'])
                # Probe the actual reply source, never arbitrary URLs supplied in a UDP packet.
                scheme = 'https' if data.get('scheme') == 'https' else 'http'
                url = endpoint_url(source[0], int(data['port']), scheme=scheme)
                add_candidate(data['id'], str(data.get('name', '电脑')), url)
            except (OSError, ValueError, AttributeError, TypeError):
                continue
    finally:
        udp.close()
        if browser:
            browser.cancel()
        if zeroconf:
            zeroconf.close()
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(probe, url, device['id']): (device, url)
                   for device in found.values() for url in device['urls']}
        verified = {}
        for future in as_completed(futures):
            device, url = futures[future]
            if future.result():
                entry = verified.setdefault(device['id'], {**device, 'urls': []})
                entry['urls'].append(url)
    for device in verified.values():
        device['urls'].sort(key=lambda url: ('127.0.0.1' in url or '[::1]' in url, '[' in url))
    return list(verified.values())
