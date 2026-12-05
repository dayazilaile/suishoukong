"""Suishoukong desktop startup window, using the same LAN service as the CLI."""
import argparse
import ctypes
import http.client
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import traceback
import webbrowser

from app_version import VERSION
from controller import WindowsController
from network import Advertiser, addresses
from server import RemoteServer


def data_directory():
    base = Path(os.environ.get('LOCALAPPDATA', Path.home()))
    return base / 'Suishoukong'


def validate_port(value):
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ValueError('请输入 1 到 65535 之间的端口号。') from None
    if not 1 <= port <= 65535:
        raise ValueError('请输入 1 到 65535 之间的端口号。')
    return port


def save_port(path, port):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            json.dump({'port': port}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class RemoteWindow:
    def __init__(self, root, *, controller_factory=WindowsController, settings_path=None,
                 port=None, control_only=False, advertise=True):
        import tkinter as tk
        from tkinter import ttk
        self.root = root
        self.controller_factory = controller_factory
        self.settings_path = settings_path or data_directory() / 'desktop-settings.json'
        self.control_only = control_only
        self.advertise = advertise
        self.server = None
        self.thread = None
        self.advertiser = None
        default_port = 8766 if control_only else 8765
        self.status = tk.StringVar(value='启动后，手机可搜索这台电脑并输入配对码。')
        if port is None and self.settings_path.exists():
            try:
                default_port = validate_port(json.loads(self.settings_path.read_text(encoding='utf-8'))['port'])
            except (OSError, ValueError, KeyError, TypeError):
                self.status.set('已使用默认端口，启动时会更新端口配置。')
        self.port_text = tk.StringVar(value=str(port if port is not None else default_port))
        self.pair_code = tk.StringVar(value='启动后显示')
        root.title(f'随手控 v{VERSION} · 局域网遥控器')
        root.minsize(590, 470)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.report_callback_exception = lambda kind, error, tb: report_error(
            error, ''.join(traceback.format_exception(kind, error, tb)))
        frame = ttk.Frame(root, padding=24)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text='随手控', font=('Microsoft YaHei UI', 23, 'bold')).grid(
            row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(frame, text=f'窗口切换 · 演示翻页 · 音乐控制\n本电脑 {socket.gethostname()}').grid(
            row=1, column=0, columnspan=3, sticky='w', pady=(8, 18))
        ttk.Label(frame, text='服务端口').grid(row=2, column=0, sticky='w', padx=(0, 12))
        self.port_entry = ttk.Entry(frame, textvariable=self.port_text, width=12)
        self.port_entry.grid(row=2, column=1, sticky='w')
        self.start_button = ttk.Button(frame, text='启动随手控', command=self.start_clicked)
        self.start_button.grid(row=2, column=2, sticky='e')
        ttk.Label(frame, text='本电脑配对码').grid(row=3, column=0, sticky='w', pady=(18, 0))
        ttk.Label(frame, textvariable=self.pair_code, font=('Consolas', 25, 'bold')).grid(
            row=4, column=0, columnspan=3, sticky='w', pady=(4, 12))
        ttk.Label(frame, textvariable=self.status, wraplength=530).grid(
            row=5, column=0, columnspan=3, sticky='w', pady=(0, 14))
        self.address_box = tk.Text(frame, height=5, width=60, wrap='word', state='disabled')
        self.address_box.grid(row=6, column=0, columnspan=3, sticky='ew')
        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky='w', pady=(16, 0))
        self.open_button = ttk.Button(buttons, text='连接页面与二维码', command=self.open_page, state='disabled')
        self.open_button.pack(side='left', padx=(0, 10))
        self.stop_button = ttk.Button(buttons, text='停止服务', command=self.stop_clicked, state='disabled')
        self.stop_button.pack(side='left')
        ttk.Label(frame, text='手机打开随手控 → 选择电脑 → 输入配对码。运行期间保持此窗口开启。',
                  wraplength=530, foreground='#666666').grid(row=8, column=0, columnspan=3, sticky='w', pady=(16, 0))
        if control_only:
            self.pair_code.set('控制端模式')
            self.status.set('启动后打开查找页面，选择要控制的电脑。')

    def set_addresses(self, text):
        self.address_box.configure(state='normal')
        self.address_box.delete('1.0', 'end')
        self.address_box.insert('1.0', text)
        self.address_box.configure(state='disabled')

    def start(self):
        if self.server is not None:
            return
        port = validate_port(self.port_text.get())
        controller = None if self.control_only else self.controller_factory()
        host = '127.0.0.1' if self.control_only else ('::' if socket.has_dualstack_ipv6() else '0.0.0.0')
        server = RemoteServer((host, port), controller)
        try:
            save_port(self.settings_path, port)
        except OSError:
            server.server_close()
            raise
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        try:
            thread.start()
        except RuntimeError:
            server.server_close()
            raise
        self.server = server
        self.thread = thread
        warning = ''
        if self.advertise and not self.control_only:
            self.advertiser = Advertiser(server)
            try:
                self.advertiser.start()
                warning = self.advertiser.warning
            except (OSError, ValueError) as error:
                self.advertiser.close()
                self.advertiser = None
                warning = f'自动发现暂不可用，可通过连接地址访问。{error}'
        self.pair_code.set('控制端模式' if self.control_only else server.code)
        self.status.set(warning or ('控制端已启动，点击连接页面查找电脑。' if self.control_only else '运行中，手机随手控可搜索这台电脑。'))
        self.set_addresses('\n'.join(addresses(server.server_port)))
        self.port_entry.configure(state='disabled')
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.open_button.configure(state='normal')

    def start_clicked(self):
        from tkinter import messagebox
        self.status.set('正在启动随手控…')
        self.root.update_idletasks()
        try:
            self.start()
        except (OSError, ValueError, RuntimeError) as error:
            self.stop()
            self.status.set('启动失败，请检查端口占用和错误提示。')
            messagebox.showerror('随手控启动失败', str(error), parent=self.root)

    def open_page(self):
        if self.server is not None:
            webbrowser.open(f'http://127.0.0.1:{self.server.server_port}/devices')

    def stop(self):
        if self.advertiser is not None:
            self.advertiser.close()
            self.advertiser = None
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=3)
            self.server = None
            self.thread = None
        self.pair_code.set('控制端模式' if self.control_only else '启动后显示')
        self.port_entry.configure(state='normal')
        self.start_button.configure(state='normal')
        self.stop_button.configure(state='disabled')
        self.open_button.configure(state='disabled')
        self.set_addresses('')

    def stop_clicked(self):
        self.stop()
        self.status.set('服务已停止，重新启动会生成新的配对码。')

    def close(self):
        from tkinter import messagebox
        if self.server is not None and not messagebox.askyesno(
                '关闭随手控', '关闭窗口会停止遥控服务，是否关闭？', parent=self.root):
            return
        self.stop()
        self.root.destroy()


def report_error(error, detail=None):
    path = data_directory() / 'startup.log'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as output:
            output.write((detail or traceback.format_exc()) + '\n')
    except OSError:
        path = None
    message = f'随手控 v{VERSION} 启动失败\n\n{error}'
    if path:
        message += f'\n\n日志\n{path}'
    if sys.platform == 'win32':
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW(None, message, '随手控启动错误', 0x10)
    else:
        print(message, file=sys.stderr)


def packaged_check():
    import tkinter as tk
    with tempfile.TemporaryDirectory() as directory:
        root = tk.Tk()
        root.withdraw()
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        app = RemoteWindow(root, settings_path=Path(directory) / 'settings.json', port=port)
        try:
            app.start()
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
            connection.request('GET', '/.well-known/suishoukong')
            response = connection.getresponse()
            identity = json.loads(response.read())
            assert response.status == 200 and identity['service'] == 'suishoukong' and identity['app_version'] == VERSION
            connection.close()
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
            connection.request('POST', '/api/pair', json.dumps({'code': app.server.code}),
                               {'Content-Type': 'application/json', 'X-Remote-Request': '1'})
            response = connection.getresponse()
            response.read()
            assert response.status == 200
            cookie = response.getheader('Set-Cookie').split(';')[0]
            connection.close()
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
            connection.request('GET', '/api/windows', headers={'Cookie': cookie})
            response = connection.getresponse()
            assert response.status == 200 and isinstance(json.loads(response.read())['windows'], list)
            connection.close()
            assert app.pair_code.get() == app.server.code
            app.stop()
            app.start()
            assert app.server.server_port == port
        finally:
            app.stop()
            root.destroy()


def main():
    if sys.stderr is None:
        data_directory().mkdir(parents=True, exist_ok=True)
        sys.stderr = (data_directory() / 'startup.log').open('a', encoding='utf-8', buffering=1)
    import tkinter as tk
    parser = argparse.ArgumentParser(description='随手控 · 局域网遥控器')
    parser.add_argument('--port', type=int)
    parser.add_argument('--control', action='store_true')
    parser.add_argument('--check-startup', action='store_true')
    args = parser.parse_args()
    if args.check_startup:
        packaged_check()
        return
    root = tk.Tk()
    RemoteWindow(root, port=args.port, control_only=args.control)
    root.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        report_error(error)
        sys.exit(1)
