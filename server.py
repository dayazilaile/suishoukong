"""LAN remote for a Windows desktop, using only the Python standard library."""
import argparse
import os
import io
import uuid
import webbrowser
from collections import deque
from contextlib import contextmanager
import hmac
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import ssl
import ipaddress
import threading
import time
from urllib.parse import parse_qs, urlsplit

from app_version import VERSION
from controller import ACTIONS, WindowsController
from network import Advertiser, addresses, discover
from presentations import PresentationManager
from shared_files import SharedFiles
from connections import connection_report, inspect_endpoint, connection_link
import qrcode
import qrcode.image.svg

WEB = Path(__file__).parent / 'web'
SESSION_TTL = 12 * 60 * 60


class RemoteServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != 'nt'

    def __init__(self, address, controller, shared_root=None, presentation_factory=PresentationManager,
                 tls_cert='', tls_key='', allow_input=True):
        self._closing = False
        self.tls = None
        self.scheme = 'http'
        self.bluetooth_status = '未启用'
        self.allow_input = bool(allow_input)
        if bool(tls_cert) != bool(tls_key):
            raise ValueError('HTTPS 需要同时选择 PEM 证书链与 PEM 私钥。')
        if tls_cert:
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
            self.tls.load_cert_chain(tls_cert, tls_key, password=lambda: '')
            self.scheme = 'https'
        files = SharedFiles(shared_root)
        if ':' in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)
        self.controller = controller
        self.file_lock = threading.RLock()
        self.shared_files = files
        self.presentation_factory = presentation_factory
        self._presentations = None
        self.device_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, socket.gethostname() + str(uuid.getnode())))
        self.scan_lock = threading.Lock()
        self.scan_cache = []
        self.scan_time = 0
        self.code = ''.join(secrets.choice('0123456789') for _ in range(8))
        self.sessions = {}
        self.attempts = {}
        self.lock = threading.Lock()
        self.desktop_lock = threading.RLock()

    def set_shared_root(self, root):
        files = SharedFiles(root)
        with self.file_lock:
            self.shared_files = files

    @contextmanager
    def desktop_operation(self, timeout=2):
        if not self.desktop_lock.acquire(timeout=timeout):
            raise RuntimeError('电脑正在处理其他操作，本次请求未执行，请稍后重试。')
        try:
            yield
        finally:
            self.desktop_lock.release()

    @property
    def presentations(self):
        with self.desktop_lock:
            if self._closing:
                raise RuntimeError('遥控服务已停止。')
            if self._presentations is None:
                self._presentations = self.presentation_factory(self.controller)
            return self._presentations

    def server_close(self):
        lock = getattr(self, 'desktop_lock', None)
        if lock is not None:
            with lock:
                self._closing = True
                presentations = self._presentations
            if presentations is not None:
                presentations.close()
        super().server_close()

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        if self.tls:
            try:
                connection.settimeout(5)
                connection = self.tls.wrap_socket(connection, server_side=True)
            except (OSError, ValueError):
                connection.close()
                raise
        return connection, address

    def identity(self):
        return {'service': 'suishoukong', 'version': 1, 'app_version': VERSION, 'id': self.device_id,
                'name': socket.gethostname(), 'port': self.server_port,
                'controllable': self.controller is not None,
                'scheme': self.scheme, 'urls': addresses(self.server_port, self.scheme)}

    def nearby(self):
        with self.scan_lock:
            if time.monotonic() - self.scan_time > 5:
                self.scan_cache = discover()
                self.scan_time = time.monotonic()
            return self.scan_cache


class Handler(BaseHTTPRequestHandler):
    server_version = f'Suishoukong/{VERSION}'

    def log_message(self, *_):
        pass  # Pairing credentials and window titles never enter request logs.

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass  # A disappearing network/closed WebView is a normal disconnect.

    def respond(self, status, data, cookie=None):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.headers_common('application/json; charset=utf-8', len(body))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(body)

    def headers_common(self, content_type, length):
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def session(self):
        try:
            jar = cookies.SimpleCookie(self.headers.get('Cookie', ''))
            token = jar['remote_session'].value if 'remote_session' in jar else ''
        except cookies.CookieError:
            return None
        with self.server.lock:
            session = self.server.sessions.get(token)
            if session and session['expires'] > time.monotonic():
                return token
            self.server.sessions.pop(token, None)
        return None

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/.well-known/suishoukong':
            if self.server.controller is None:
                return self.respond(404, {'error': '这是控制端。'})
            return self.respond(200, self.server.identity())
        if path == '/api/discover':
            return self.respond(200, {'devices': self.server.nearby()})
        if path == '/api/addresses':
            return self.respond(200, self.server.identity())
        if path == '/api/connections':
            return self.respond(200, connection_report(self.server.server_port, self.server.scheme,
                                                       self.server.bluetooth_status))
        if path == '/connect.svg':
            candidates = [url for url in addresses(self.server.server_port, self.server.scheme)
                          if '127.0.0.1' not in url and '[::1]' not in url]
            if not candidates:
                return self.respond(409, {'error': '尚未检测到网络连接。'})
            requested = parse_qs(urlsplit(self.path).query).get('address', [candidates[0]])[0]
            if requested not in candidates:
                return self.respond(400, {'error': '请选择此电脑当前公布的网络地址。'})
            app_link = parse_qs(urlsplit(self.path).query).get('mode', ['browser'])[0] == 'app'
            content = connection_link(requested, self.server.device_id) if app_link else requested
            image = qrcode.make(content, image_factory=qrcode.image.svg.SvgPathImage)
            output = io.BytesIO()
            image.save(output)
            body = output.getvalue()
            self.send_response(200)
            self.headers_common('image/svg+xml', len(body))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith('/api/'):

            if not self.session():
                return self.respond(401, {'error': '请先输入配对码。'})
            try:
                query = parse_qs(urlsplit(self.path).query)
                if path == '/api/presentations':
                    return self.respond(200, self.server.presentations.call('state', query.get('document', [''])[0]))
                if path == '/api/slide.png':
                    body = self.server.presentations.call('preview', query.get('document', [''])[0],
                                                          int(query.get('slide', ['0'])[0]))
                    self.send_response(200)
                    self.headers_common('image/png', len(body))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == '/api/files':
                    offset = int(query.get('offset', ['0'])[0])
                    if offset < 0:
                        raise ValueError('文件页码无效。')
                    with self.server.file_lock:
                        result = self.server.shared_files.list(query.get('path', [''])[0], offset)
                    return self.respond(200, result)
            except (ValueError, RuntimeError, OSError) as error:
                return self.respond(409, {'error': str(error)})
            if path == '/api/status':
                if self.server.controller is None:
                    return self.respond(409, {'error': '这是控制端，请从查找页面选择被控电脑。'})
                return self.respond(200, {'computer': socket.gethostname(), 'platform': 'Windows',
                                         'app_version': VERSION, 'allow_input': self.server.allow_input})
            if path == '/api/windows':
                try:
                    with self.server.desktop_lock:
                        windows = self.server.controller.windows()
                    return self.respond(200, {'windows': windows})
                except RuntimeError as error:
                    return self.respond(409, {'error': str(error)})
            return self.respond(404, {'error': '接口不存在。'})
        assets = {'/': ('index.html', 'text/html; charset=utf-8'),
                  '/devices': ('devices.html', 'text/html; charset=utf-8'),
                  '/devices.js': ('devices.js', 'text/javascript; charset=utf-8'),
                  '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                  '/transport.js': ('transport.js', 'text/javascript; charset=utf-8'),
                  '/style.css': ('style.css', 'text/css; charset=utf-8')}
        if path not in assets:
            return self.respond(404, {'error': '页面不存在。'})
        filename, content_type = assets[path]
        body = (WEB / filename).read_bytes()
        self.send_response(200)
        self.headers_common(content_type, len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # Custom header + JSON blocks cross-origin HTML form requests, including pairing.
        origin = self.headers.get('Origin')
        if (self.headers.get('X-Remote-Request') != '1'
                or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'
                or (origin and origin != self.server.scheme + '://' + self.headers.get('Host', ''))):
            return self.respond(403, {'error': '请求来源无效。'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 1 or length > 131072:
                raise ValueError()
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, UnicodeDecodeError, RecursionError, TimeoutError):
            return self.respond(400, {'error': '请求格式无效。'})
        path = urlsplit(self.path).path
        if path == '/api/connect':
            # A controller page must not turn a remotely accessible host into a scanner.
            try:
                local = ipaddress.ip_address(self.client_address[0]).is_loopback
                mapped = getattr(ipaddress.ip_address(self.client_address[0]), 'ipv4_mapped', None)
                local = local or bool(mapped and mapped.is_loopback)
            except ValueError:
                local = False
            if not local:
                return self.respond(403, {'error': '地址检测只能在本机控制页面使用；手机请使用安卓客户端补充地址。'})
            if not isinstance(data.get('url'), str):
                return self.respond(400, {'error': '请输入电脑地址。'})
            return self.respond(200, inspect_endpoint(data['url']))
        if path == '/api/pair':
            return self.pair(data)
        token = self.session()
        if not token:
            return self.respond(401, {'error': '连接已过期，请重新配对。'})
        if path == '/api/logout':
            with self.server.lock:
                self.server.sessions.pop(token, None)
            return self.respond(200, {'ok': True}, 'remote_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
        try:
            with self.server.desktop_operation(0.35 if path == '/api/input' else 2):
                if self.server._closing or self.session() != token:
                    return self.respond(401, {'error': '连接已撤销或服务已停止，请重新配对。'})
                if self.server.controller is None:
                    return self.respond(409, {'error': '此设备运行在控制端模式。'})
                if path == '/api/input':
                    if not self.server.allow_input:
                        return self.respond(409, {'error': '电脑端已关闭触控板与键盘输入权限。'})
                    self.server.controller.input(data)
                    return self.respond(200, {'ok': True})
                if path == '/api/window/state' and isinstance(data.get('id'), str) and isinstance(data.get('fingerprint'), str):
                    self.server.controller.window_state(data['id'], data['fingerprint'], data.get('state'))
                    return self.respond(200, {'ok': True})
                if path == '/api/window/close' and isinstance(data.get('id'), str) and isinstance(data.get('fingerprint'), str):
                    self.server.controller.close_window(data['id'], data['fingerprint'])
                    return self.respond(200, {'ok': True})
                if path == '/api/window/tab' and isinstance(data.get('id'), str) and data.get('direction') in ('previous', 'next'):
                    self.server.controller.switch_tab(data['id'], data['direction'])
                    return self.respond(200, {'ok': True})
                if path == '/api/presentation/select' and isinstance(data.get('document'), str):
                    return self.respond(200, self.server.presentations.call('select', data['document']))
                if path == '/api/presentation/action' and isinstance(data.get('document'), str) and isinstance(data.get('action'), str):
                    return self.respond(200, self.server.presentations.call('action', data['document'], data['action']))
                if path == '/api/files/open' and isinstance(data.get('path'), str):
                    with self.server.file_lock:
                        self.server.shared_files.open(data['path'])
                    return self.respond(200, {'ok': True})
                if (path == '/api/action' and isinstance(data.get('action'), str)
                        and data['action'] in ACTIONS):
                    self.server.controller.press(data['action'])
                elif path == '/api/activate' and isinstance(data.get('id'), str):
                    self.server.controller.activate(data['id'])
                else:
                    return self.respond(400, {'error': '不支持的操作。'})
            return self.respond(200, {'ok': True})
        except (RuntimeError, ValueError, OSError) as error:
            return self.respond(409, {'error': str(error)})

    def pair(self, data):
        now = time.monotonic()
        ip = self.client_address[0]
        with self.server.lock:
            # Bound retained state and expire old attempts and sessions.
            self.server.attempts = {key: values for key, values in self.server.attempts.items()
                                    if values and values[-1] > now - 60}
            attempts = self.server.attempts.setdefault(ip, deque(maxlen=5))
            while attempts and attempts[0] <= now - 60:
                attempts.popleft()
            if len(attempts) >= 5 or len(self.server.attempts) > 1024:
                return self.respond(429, {'error': '尝试次数过多，请一分钟后重试。'})
            attempts.append(now)
            code = data.get('code')
            if not isinstance(code, str) or not hmac.compare_digest(code.encode(), self.server.code.encode()):
                return self.respond(403, {'error': '配对码不正确，请查看被控电脑上显示的配对码。'})
            self.server.sessions = {key: value for key, value in self.server.sessions.items()
                                    if value['expires'] > now}
            if len(self.server.sessions) >= 100:
                return self.respond(429, {'error': '连接数量已满，请重启服务后再试。'})
            token = secrets.token_urlsafe(32)
            self.server.sessions[token] = {'expires': now + SESSION_TTL}
        secure = '; Secure' if self.server.scheme == 'https' else ''
        self.respond(200, {'ok': True}, f'remote_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}{secure}')




def main():
    parser = argparse.ArgumentParser(description='Windows 局域网遥控器')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--control', action='store_true', help='只查找并控制其他电脑')
    parser.add_argument('--tls-cert', default='', help='HTTPS PEM 证书链')
    parser.add_argument('--tls-key', default='', help='HTTPS PEM 私钥')
    parser.add_argument('--bluetooth', action='store_true', help='启用需要系统配对与加密的 Windows 蓝牙直连')
    args = parser.parse_args()
    try:
        host = '127.0.0.1' if args.control else ('::' if socket.has_dualstack_ipv6() else '0.0.0.0')
        server = RemoteServer((host, args.port), None if args.control else WindowsController(),
                              tls_cert=args.tls_cert, tls_key=args.tls_key)
    except (RuntimeError, OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    advertiser = None
    bluetooth = None
    if args.bluetooth and not args.control:
        from bluetooth_link import BluetoothLink
        try:
            bluetooth = BluetoothLink(server)
            bluetooth.start()
            server.bluetooth_status = '运行中，先在系统蓝牙设置中配对'
        except (RuntimeError, OSError) as error:
            server.bluetooth_status = f'不可用：{error}'
        print('蓝牙直连：' + server.bluetooth_status, flush=True)
    if not args.control:
        advertiser = Advertiser(server)
        try:
            advertiser.start()
            if advertiser.warning:
                print(advertiser.warning, flush=True)
        except OSError as error:
            print(f'自动发现暂不可用，仍可通过地址连接：{error}', flush=True)
    print('\n随手控已启动。局域网连接地址：', flush=True)
    for address in addresses(server.server_port, server.scheme):
        print(f'  {address}', flush=True)
    webbrowser.open(f'{server.scheme}://127.0.0.1:{server.server_port}/devices')
    print(f'\n配对码：{server.code}\n按 Ctrl+C 停止。重启会撤销所有连接并更换配对码。', flush=True)
    print('请仅在可信的私人网络使用，不要将此端口转发到公网。', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if advertiser:
            advertiser.close()
        if bluetooth:
            bluetooth.close()
        server.server_close()


if __name__ == '__main__':
    main()
