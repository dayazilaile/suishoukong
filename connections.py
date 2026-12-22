"""Direct endpoint validation and actionable diagnostics; no relay or subnet scanning."""
import ipaddress
import json
import re
import socket
import ssl
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, parse_qs, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def parse_connection(value):
    """Connection links identify a computer; they never carry pairing credentials."""
    value = str(value).strip()
    if value.lower().startswith('suishoukong:'):
        parsed = urlsplit(value)
        if parsed.netloc != 'connect' or parsed.path not in ('', '/') or parsed.fragment:
            raise ValueError('随手控连接码格式无效。')
        query = parse_qs(parsed.query, strict_parsing=True)
        if set(query) != {'address', 'device'} or any(len(v) != 1 for v in query.values()):
            raise ValueError('连接码需要唯一的电脑地址和设备标识。')
        device = str(uuid.UUID(query['device'][0]))
        return normalize_address(query['address'][0]), device
    return normalize_address(value), None


def connection_link(url, device):
    return 'suishoukong://connect?' + urlencode({'address': normalize_address(url), 'device': str(uuid.UUID(device))})


def normalize_address(value, *, allow_loopback=False):
    value = str(value).strip()
    if not value or len(value) > 2048 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError('请输入电脑 IP、域名或完整的 HTTP/HTTPS 地址。')
    if '://' not in value:
        # A bare IPv6 address has no unambiguous port; brackets permit a port.
        try:
            ip = ipaddress.ip_address(value.split('%')[0])
        except ValueError:
            ip = None
        value = 'http://' + ('[' + value + ']' if ip and ip.version == 6 else value)
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.path not in ('', '/')):
            raise ValueError()
        host = parsed.hostname
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == 'https' else 8765)
        if not host or not 1 <= port <= 65535:
            raise ValueError()
        raw, separator, scope = host.replace('%25', '%').partition('%')
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            if separator:
                raise ValueError()
            host = host.encode('idna').decode('ascii').lower().rstrip('.')
            if len(host) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                                     for part in host.split('.')):
                raise ValueError()
            if not allow_loopback and host == 'localhost':
                raise ValueError()
        else:
            if address.is_unspecified or address.is_multicast or (address.is_loopback and not allow_loopback):
                raise ValueError()
            if separator and (not address.is_link_local or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}', scope)):
                raise ValueError()
            host = str(address)
            if address.version == 6:
                host = '[' + host + ('%25' + scope if separator else '') + ']'
        return f'{parsed.scheme}://{host}:{port}'
    except (ValueError, UnicodeError):
        raise ValueError('地址格式无效。示例：192.168.1.20:8765、[IPv6地址]:8765 或 https://电脑域名:8765。') from None


def inspect_endpoint(value, *, expected_id=None, timeout=2, allow_loopback=False):
    try:
        if str(value).lower().startswith('suishoukong:'):
            url, linked_id = parse_connection(value)
            if expected_id and expected_id != linked_id:
                raise ValueError('连接码的电脑标识不匹配。')
            expected_id = linked_id
        else:
            url = normalize_address(value, allow_loopback=allow_loopback)
    except ValueError as error:
        return {'ok': False, 'kind': 'address', 'message': str(error)}
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(url + '/.well-known/suishoukong', timeout=timeout) as response:
            payload = response.read(8193)
            if len(payload) > 8192:
                raise ValueError('响应过大')
            data = json.loads(payload)
        if not isinstance(data, dict) or data.get('service') != 'suishoukong' or not data.get('controllable'):
            raise ValueError('不是随手控被控端')
        uuid.UUID(data.get('id', ''))
        if expected_id and data['id'] != expected_id:
            return {'ok': False, 'kind': 'identity', 'url': url, 'message': '此地址现在属于另一台电脑，请重新确认。'}
        return {'ok': True, 'url': url, 'device': data,
                'message': '电脑可达，可以连接并输入配对码。'}
    except HTTPError as error:
        return {'ok': False, 'kind': 'http', 'url': url,
                'message': f'地址返回 HTTP {error.code}。可能是认证门户、其他服务或重定向，请确认电脑地址和端口。'}
    except (ValueError, TypeError, AttributeError):
        return {'ok': False, 'kind': 'service', 'url': url, 'message': '地址可访问，但没有返回有效的随手控设备信息。'}
    except (OSError, URLError) as error:
        reason = getattr(error, 'reason', error)
        if isinstance(reason, ssl.SSLError):
            kind, message = 'tls', 'HTTPS 证书验证失败或 TLS 连接失败。请使用证书覆盖的域名，并安装可信证书。不会忽略证书错误或退回 HTTP。'
        elif isinstance(reason, socket.gaierror):
            kind, message = 'dns', '域名无法解析。请检查域名、DNS 或改用电脑当前的 IP 地址。'
        elif isinstance(reason, ConnectionRefusedError):
            kind, message = 'refused', '连接被拒绝。请启动电脑端，确认端口及 HTTP/HTTPS 协议。'
        else:
            kind, message = 'unreachable', '连接超时或网络不可达。请检查路由、防火墙和网络隔离；只凭地址无法穿过完全隔离的网络。'
        return {'ok': False, 'kind': kind, 'url': url, 'message': message}


def address_scope(value):
    address = ipaddress.ip_address(value.split('%')[0])
    if address.is_loopback:
        return '本机地址，仅此电脑可用'
    if address.is_link_local:
        return '链路本地地址，仅同一链路可用'
    if address.version == 6 and address in ipaddress.ip_network('fc00::/7'):
        return 'IPv6 唯一本地地址，不能公网直连'
    if address.is_global:
        return '公网地址，仍需路由和防火墙允许访问'
    return '内部或保留地址，需要网络允许互访'


def connection_report(port, scheme='http', bluetooth='未启用'):
    from network import endpoint_url, interfaces
    adapters = [{'interface': item['interface'], 'url': endpoint_url(item['ip'], port, item['scope'], scheme),
                 'scope': address_scope(item['ip'])} for item in interfaces()]
    return {'adapters': adapters, 'bluetooth': bluetooth,
            'notes': ['自动发现依赖 mDNS/UDP，同网段被过滤时也可手动输入电脑地址。',
                      '有线与 Wi-Fi、热点、USB 共享、蓝牙 PAN、已有 VPN 都可承载 IP；两端必须已有可达路由。',
                      'RFCOMM 蓝牙直连不依赖 IP 网络，但手机和电脑必须都有可用蓝牙并完成系统配对。',
                      '跨网不会自动绕过学校隔离、认证或 NAT；本版本不含中继、打洞服务或 UPnP 开放端口。',
                      '公网直连请启用 HTTPS 并使用受信任且覆盖访问地址的证书。']}
