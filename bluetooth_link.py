"""Optional authenticated Windows RFCOMM transport, sharing the existing HTTP API.

The wire format is bounded JSON lines. No raw shell, arbitrary URLs or insecure
RFCOMM sockets are exposed. Radio pairing/encryption is provided by Windows.
"""
import ctypes
import http.client
import json
import socket
import sys
import threading
import uuid

SERVICE_UUID = 'bc2aebd0-d23e-4df1-a7b6-f974112eb0c7'
MAX_LINE = 16384
MAX_RESPONSE = 262144
GET_PATHS = {'/.well-known/suishoukong', '/api/status', '/api/windows', '/api/presentations'}
POST_PATHS = {'/api/pair', '/api/logout', '/api/action', '/api/activate',
              '/api/input', '/api/window/state',
              '/api/window/close', '/api/window/tab', '/api/presentation/select', '/api/presentation/action'}


class Guid(ctypes.Structure):
    _fields_ = [('data1', ctypes.c_uint32), ('data2', ctypes.c_uint16),
                ('data3', ctypes.c_uint16), ('data4', ctypes.c_ubyte * 8)]


class BthAddress(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('family', ctypes.c_uint16), ('address', ctypes.c_uint64),
                ('service', Guid), ('port', ctypes.c_uint32)]


class SocketAddress(ctypes.Structure):
    _fields_ = [('address', ctypes.c_void_p), ('length', ctypes.c_int)]


class CsAddress(ctypes.Structure):
    _fields_ = [('local', SocketAddress), ('remote', SocketAddress),
                ('type', ctypes.c_int), ('protocol', ctypes.c_int)]


class QuerySet(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('name', ctypes.c_wchar_p), ('service', ctypes.POINTER(Guid)),
                ('version', ctypes.c_void_p), ('comment', ctypes.c_wchar_p), ('namespace', ctypes.c_uint32),
                ('provider', ctypes.c_void_p), ('context', ctypes.c_wchar_p), ('protocol_count', ctypes.c_uint32),
                ('protocols', ctypes.c_void_p), ('query', ctypes.c_wchar_p), ('address_count', ctypes.c_uint32),
                ('addresses', ctypes.POINTER(CsAddress)), ('flags', ctypes.c_uint32), ('blob', ctypes.c_void_p)]


class Registration:
    def __init__(self, address, port):
        self.api = ctypes.WinDLL('Ws2_32')
        self.api.WSASetServiceW.argtypes = [ctypes.POINTER(QuerySet), ctypes.c_int, ctypes.c_uint32]
        self.api.WSASetServiceW.restype = ctypes.c_int
        self.api.WSAGetLastError.restype = ctypes.c_int
        self.guid = Guid.from_buffer_copy(uuid.UUID(SERVICE_UUID).bytes_le)
        self.address = BthAddress(32, int(address.replace(':', ''), 16), Guid(), port)
        self.cs = CsAddress(SocketAddress(ctypes.addressof(self.address), ctypes.sizeof(self.address)),
                            SocketAddress(), socket.SOCK_STREAM, 3)
        self.query = QuerySet(size=ctypes.sizeof(QuerySet), name='Suishoukong',
                              service=ctypes.pointer(self.guid), comment='随手控蓝牙直连', namespace=16,
                              address_count=1, addresses=ctypes.pointer(self.cs))
        if self.api.WSASetServiceW(ctypes.byref(self.query), 0, 0):
            raise OSError(self.api.WSAGetLastError(), '蓝牙 SDP 服务注册失败')

    def close(self):
        self.api.WSASetServiceW(ctypes.byref(self.query), 2, 0)


def api_request(server, peer, request, cookie=''):
    """Invoke precisely the same handler/authentication without downgrading TLS."""
    from server import Handler
    if server._closing:
        return {'status': 409, 'data': {'error': '遥控服务已停止。'}}, ''
    method, path = request.get('method'), request.get('path')
    if (method == 'GET' and path not in GET_PATHS) or (method == 'POST' and path not in POST_PATHS) or method not in ('GET', 'POST'):
        return {'status': 400, 'data': {'error': '蓝牙不支持此接口。'}}, cookie
    body = json.dumps(request.get('body', {}), ensure_ascii=False).encode('utf-8')
    client, handler = socket.socketpair()
    client.settimeout(12)
    handler.settimeout(12)

    def serve():
        try:
            Handler(handler, (peer, 0), server)
        except OSError:
            pass
        finally:
            handler.close()

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        headers = f'{method} {path} HTTP/1.0\r\nHost: bluetooth.local\r\nX-Remote-Request: 1\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n'
        if cookie:
            headers += 'Cookie: ' + cookie + '\r\n'
        client.sendall(headers.encode('ascii') + b'\r\n' + body)
        response = http.client.HTTPResponse(client)
        response.begin()
        payload = response.read(MAX_RESPONSE + 1)
        if len(payload) > MAX_RESPONSE:
            raise ValueError('响应过大，请改用网络连接。')
        new_cookie = response.getheader('Set-Cookie')
        if new_cookie:
            cookie = new_cookie.split(';', 1)[0]
        return {'status': response.status, 'data': json.loads(payload)}, cookie
    finally:
        client.close()
        worker.join(timeout=1)


class BluetoothLink:
    def __init__(self, server):
        self.server = server
        self.listener = None
        self.registration = None
        self.thread = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.clients = set()
        self.slots = threading.BoundedSemaphore(2)

    def start(self):
        if sys.platform != 'win32' or not hasattr(socket, 'AF_BLUETOOTH'):
            raise RuntimeError('蓝牙直连需要 Windows 蓝牙适配器与系统驱动。')
        try:
            listener = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            self.listener = listener
            listener.setsockopt(3, ctypes.c_int(0x80000001).value, 1)  # SO_BTH_AUTHENTICATE
            listener.setsockopt(3, 2, 1)  # SO_BTH_ENCRYPT
            listener.bind(('00:00:00:00:00:00', 0xffffffff))  # BT_PORT_ANY
            listener.listen(2)
            listener.settimeout(0.5)
            address, port = listener.getsockname()
            self.registration = Registration(address, port)
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()
        except Exception:
            self.close()
            raise

    def run(self):
        while not self.stop_event.is_set():
            try:
                client, address = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self.slots.acquire(blocking=False):
                client.close()
                continue
            with self.lock:
                if self.stop_event.is_set():
                    client.close()
                    self.slots.release()
                    break
                self.clients.add(client)
            threading.Thread(target=self.serve_client, args=(client, str(address[0])), daemon=True).start()

    def serve_client(self, client, peer):
        cookie = ''
        try:
            client.settimeout(120)
            with client.makefile('rb') as incoming:
                while not self.stop_event.is_set():
                    line = incoming.readline(MAX_LINE + 1)
                    if not line:
                        return
                    if len(line) > MAX_LINE or not line.endswith(b'\n'):
                        return
                    try:
                        request = json.loads(line)
                        if not isinstance(request, dict):
                            raise ValueError()
                        response, cookie = api_request(self.server, peer, request, cookie)
                    except (ValueError, TypeError, AttributeError, RuntimeError):
                        response = {'status': 400, 'data': {'error': '蓝牙请求无效。'}}
                    client.sendall(json.dumps(response, ensure_ascii=False).encode('utf-8') + b'\n')
        except (OSError, UnicodeError):
            pass
        finally:
            client.close()
            with self.lock:
                self.clients.discard(client)
            self.slots.release()

    def close(self):
        self.stop_event.set()
        if self.listener:
            self.listener.close()
        with self.lock:
            clients = list(self.clients)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()
        if self.thread:
            self.thread.join(timeout=2)
        if self.registration:
            self.registration.close()
            self.registration = None
