"""Suishoukong desktop startup window, using the same LAN service as the CLI."""
import argparse
import ctypes
import http.client
import json
import os
from queue import Empty, Queue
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
from shared_files import SharedFiles
from tray import TrayIcon
from bluetooth_link import BluetoothLink
from connections import connection_report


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


def save_port(path, port, shared_folder='', *, tls_cert='', tls_key='', bluetooth=False, allow_input=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            json.dump({'port': port, 'shared_folder': shared_folder, 'tls_cert': tls_cert,
                       'tls_key': tls_key, 'bluetooth': bool(bluetooth), 'allow_input': bool(allow_input)}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class RemoteWindow:
    def __init__(self, root, *, controller_factory=WindowsController, settings_path=None,
                 port=None, control_only=False, advertise=True, tray_factory=TrayIcon,
                 bluetooth_factory=BluetoothLink):
        import tkinter as tk
        from tkinter import ttk
        self.root = root
        style = ttk.Style(root)
        if 'clam' in style.theme_names():
            style.theme_use('clam')
        root.configure(background='#101715')
        style.configure('.', background='#101715', foreground='#edf4e9', font=('Segoe UI', 10))
        style.configure('TFrame', background='#101715')
        style.configure('TLabel', background='#101715', foreground='#edf4e9')
        style.configure('TButton', background='#263b2c', foreground='#e2efd9', padding=(12, 8), borderwidth=0)
        style.map('TButton', background=[('active', '#38533b'), ('disabled', '#1c2920')], foreground=[('disabled', '#728475')])
        style.configure('Accent.TButton', background='#c0f17d', foreground='#1e321d', padding=(15, 9))
        style.map('Accent.TButton', background=[('active', '#d2ff9b'), ('disabled', '#415138')])
        style.configure('TEntry', fieldbackground='#17231b', foreground='#e8f4e1', insertcolor='#c0f17d', padding=7)
        style.map('TEntry', fieldbackground=[('readonly', '#17231b')], foreground=[('disabled', '#8b9e88')])
        style.configure('TCheckbutton', background='#101715', foreground='#e2efd9', padding=5)
        self.controller_factory = controller_factory
        self.settings_path = settings_path or data_directory() / 'desktop-settings.json'
        self.control_only = control_only
        self.advertise = advertise
        self.server = None
        self.thread = None
        self.advertiser = None
        self.bluetooth_link = None
        self.bluetooth_factory = bluetooth_factory
        self.bluetooth_status = '未启用'
        self.tray = None
        self.tray_queue = Queue()
        self.tray_job = None
        self.disposed = False
        shared_folder = ''
        settings = {}
        default_port = 8766 if control_only else 8765
        self.status = tk.StringVar(value='启动后，手机可搜索这台电脑并输入配对码。')
        if port is None and self.settings_path.exists():
            try:
                settings = json.loads(self.settings_path.read_text(encoding='utf-8'))
                default_port = validate_port(settings['port'])
                shared_folder = str(settings.get('shared_folder', ''))
            except (OSError, ValueError, KeyError, TypeError):
                settings = {}
                self.status.set('已使用默认端口，启动时会更新端口配置。')
        self.folder_text = tk.StringVar(value=shared_folder)
        self.tls_cert = tk.StringVar(value=str(settings.get('tls_cert', '')))
        self.tls_key = tk.StringVar(value=str(settings.get('tls_key', '')))
        self.bluetooth_enabled = tk.BooleanVar(value=settings.get('bluetooth') is True)
        self.input_enabled = tk.BooleanVar(value=settings.get('allow_input', True) is True)
        self.port_text = tk.StringVar(value=str(port if port is not None else default_port))
        self.pair_code = tk.StringVar(value='启动后显示')
        root.title(f'随手控 v{VERSION} · 局域网遥控器')
        root.minsize(690, 625)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.report_callback_exception = lambda kind, error, tb: report_error(
            error, ''.join(traceback.format_exception(kind, error, tb)))
        frame = ttk.Frame(root, padding=24)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text='随手控', font=('Microsoft YaHei UI', 23, 'bold')).grid(
            row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(frame, text=f'窗口 · 演示 · 音乐 · 触控板与键盘\n本电脑 {socket.gethostname()}').grid(
            row=1, column=0, columnspan=3, sticky='w', pady=(8, 18))
        ttk.Label(frame, text='服务端口').grid(row=2, column=0, sticky='w', padx=(0, 12))
        self.port_entry = ttk.Entry(frame, textvariable=self.port_text, width=12)
        self.port_entry.grid(row=2, column=1, sticky='w')
        self.start_button = ttk.Button(frame, text='启动随手控', style='Accent.TButton', command=self.start_clicked)
        self.start_button.grid(row=2, column=2, sticky='e')
        ttk.Label(frame, text='本电脑配对码').grid(row=3, column=0, sticky='w', pady=(18, 0))
        ttk.Label(frame, textvariable=self.pair_code, font=('Consolas', 25, 'bold')).grid(
            row=4, column=0, columnspan=3, sticky='w', pady=(4, 12))
        ttk.Label(frame, textvariable=self.status, wraplength=530).grid(
            row=5, column=0, columnspan=3, sticky='w', pady=(0, 14))
        self.address_box = tk.Text(frame, height=5, width=60, wrap='word', state='disabled',
                                   background='#17231b', foreground='#c0f17d', borderwidth=0, padx=12, pady=10,
                                   selectbackground='#42613b', font=('Consolas', 10))
        self.address_box.grid(row=6, column=0, columnspan=3, sticky='ew')
        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky='w', pady=(16, 0))
        self.open_button = ttk.Button(buttons, text='连接页面与二维码', command=self.open_page, state='disabled')
        self.open_button.pack(side='left', padx=(0, 10))
        self.stop_button = ttk.Button(buttons, text='停止服务', command=self.stop_clicked, state='disabled')
        self.stop_button.pack(side='left')
        ttk.Button(buttons, text='连接设置与诊断', command=self.connection_settings).pack(side='left', padx=(10, 0))
        ttk.Label(frame, text='共享文件夹（由本机选择）').grid(row=8, column=0, columnspan=3, sticky='w', pady=(16, 6))
        ttk.Entry(frame, textvariable=self.folder_text, state='readonly').grid(row=9, column=0, columnspan=2, sticky='ew')
        folder_buttons = ttk.Frame(frame)
        folder_buttons.grid(row=9, column=2, sticky='e')
        ttk.Button(folder_buttons, text='选择文件夹', command=self.select_folder).pack(side='left')
        ttk.Button(folder_buttons, text='取消共享', command=self.clear_folder).pack(side='left', padx=(6, 0))
        ttk.Button(frame, text='隐藏到托盘', command=self.close).grid(row=10, column=0, sticky='w', pady=(14, 0))
        ttk.Button(frame, text='退出随手控', command=self.request_exit).grid(row=10, column=2, sticky='e', pady=(14, 0))
        self.background_note = ttk.Label(frame, text='手机选择电脑后输入配对码。关闭按钮会收起窗口，服务继续运行。',
                                         wraplength=610, foreground='#94aa94')
        self.background_note.grid(row=11, column=0, columnspan=3, sticky='w', pady=(14, 0))
        root.bind('<Unmap>', self.minimized)
        if sys.platform == 'win32' and tray_factory is not None:
            try:
                tray = tray_factory(self.tray_queue.put, VERSION)
                if tray.start():
                    self.tray = tray
                else:
                    tray.stop()
            except Exception:
                self.tray = None
        if self.tray is None:
            self.background_note.configure(text='关闭按钮会最小化并保持服务运行。通过“退出随手控”结束程序。')
        self.tray_job = root.after(150, self.poll_tray)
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
        server = RemoteServer((host, port), controller, tls_cert=self.tls_cert.get(), tls_key=self.tls_key.get(),
                              allow_input=self.input_enabled.get())
        try:
            self.persist_settings(port)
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
        if self.bluetooth_enabled.get() and not self.control_only:
            try:
                self.bluetooth_link = self.bluetooth_factory(server)
                self.bluetooth_link.start()
                self.bluetooth_status = '运行中，手机需先在系统蓝牙设置中配对'
            except (OSError, RuntimeError) as error:
                self.bluetooth_status = f'蓝牙不可用：{error}。网络服务继续运行。'
                warning = self.bluetooth_status
                if self.bluetooth_link:
                    self.bluetooth_link.close()
                    self.bluetooth_link = None
        else:
            self.bluetooth_status = '未启用'
        server.bluetooth_status = self.bluetooth_status
        if self.folder_text.get():
            try:
                server.set_shared_root(self.folder_text.get())
            except (ValueError, OSError):
                warning = ' '.join(filter(None, [warning, '共享文件夹不可用，请重新选择。']))
        if self.advertise and not self.control_only:
            self.advertiser = Advertiser(server)
            try:
                self.advertiser.start()
                warning = ' '.join(filter(None, [warning, self.advertiser.warning]))
            except (OSError, ValueError) as error:
                self.advertiser.close()
                self.advertiser = None
                warning = f'自动发现暂不可用，可通过连接地址访问。{error}'
        self.pair_code.set('控制端模式' if self.control_only else server.code)
        self.status.set(warning or ('控制端已启动，点击连接页面查找电脑。' if self.control_only else '运行中，手机随手控可搜索这台电脑。'))
        self.set_addresses('\n'.join(addresses(server.server_port, server.scheme)))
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
            webbrowser.open(f'{self.server.scheme}://127.0.0.1:{self.server.server_port}/devices')

    def persist_settings(self, port=None):
        save_port(self.settings_path, port or validate_port(self.port_text.get()), self.folder_text.get(),
                  tls_cert=self.tls_cert.get(), tls_key=self.tls_key.get(), bluetooth=self.bluetooth_enabled.get(),
                  allow_input=self.input_enabled.get())

    def connection_settings(self):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        dialog = tk.Toplevel(self.root)
        dialog.title('随手控 · 连接设置与诊断')
        dialog.geometry('790x700')
        panel = ttk.Frame(dialog, padding=16)
        panel.pack(fill='both', expand=True)
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(8, weight=1)
        cert, key = tk.StringVar(value=self.tls_cert.get()), tk.StringVar(value=self.tls_key.get())
        bluetooth = tk.BooleanVar(value=self.bluetooth_enabled.get())
        allow_input = tk.BooleanVar(value=self.input_enabled.get())
        state = 'disabled' if self.server else 'normal'
        ttk.Label(panel, text='有线 / Wi-Fi / 热点 / USB / 蓝牙 PAN 使用已有的 IP 网络。\n'
                             '无 IP 网络时可启用 RFCOMM 蓝牙直连，但两端都需要蓝牙硬件。',
                  wraplength=740).grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 12))
        ttk.Checkbutton(panel, text='启用蓝牙直连（实验性，需要系统配对）', variable=bluetooth,
                        state=state).grid(row=1, column=0, columnspan=3, sticky='w')
        ttk.Checkbutton(panel, text='允许已配对设备使用触控板与键盘', variable=allow_input,
                        state=state).grid(row=6, column=0, columnspan=3, sticky='w', pady=(8, 0))
        def choose(variable):
            filename = filedialog.askopenfilename(parent=dialog, title='选择 PEM 文件',
                                                 filetypes=[('PEM 证书或私钥', '*.pem *.crt *.key'), ('全部文件', '*.*')])
            if filename:
                variable.set(filename)
        for row, label, variable in [(2, 'HTTPS 证书链', cert), (3, 'HTTPS 私钥', key)]:
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky='w', pady=4)
            ttk.Entry(panel, textvariable=variable, state=state).grid(row=row, column=1, sticky='ew', padx=8)
            ttk.Button(panel, text='选择', state=state, command=lambda value=variable: choose(value)).grid(row=row, column=2)
        ttk.Label(panel, text='HTTPS 可选，留空使用局域网 HTTP。证书必须受客户端信任并覆盖访问地址。\n'
                             '修改以上设置需先停止服务。学校网络隔离、NAT 和认证不会由本程序自动绕过。',
                  wraplength=740).grid(row=4, column=0, columnspan=3, sticky='w', pady=10)
        def save():
            if bool(cert.get()) != bool(key.get()):
                messagebox.showerror('连接设置', 'HTTPS 证书链与私钥需要同时设置，或同时留空。', parent=dialog)
                return
            try:
                save_port(self.settings_path, validate_port(self.port_text.get()), self.folder_text.get(),
                          tls_cert=cert.get(), tls_key=key.get(), bluetooth=bluetooth.get(), allow_input=allow_input.get())
            except (OSError, ValueError) as error:
                messagebox.showerror('设置保存失败', str(error), parent=dialog)
                return
            self.tls_cert.set(cert.get())
            self.tls_key.set(key.get())
            self.bluetooth_enabled.set(bluetooth.get())
            self.input_enabled.set(allow_input.get())
            self.status.set('连接设置已保存，下次启动服务时生效。')
            dialog.destroy()
        ttk.Button(panel, text='保存连接设置', state=state, command=save).grid(row=5, column=0, columnspan=3, sticky='w')
        ttk.Label(panel, text='本机网络信息（不能替代手机到电脑的可达性验证）').grid(
            row=7, column=0, columnspan=3, sticky='w', pady=(18, 6))
        report_box = tk.Text(panel, wrap='word', height=15, background='#17231b', foreground='#c2d7b7',
                             borderwidth=0, padx=12, pady=10)
        report_box.grid(row=8, column=0, columnspan=3, sticky='nsew')
        try:
            report = connection_report(self.server.server_port if self.server else validate_port(self.port_text.get()),
                                       self.server.scheme if self.server else ('https' if cert.get() else 'http'),
                                       self.bluetooth_status)
            lines = ['蓝牙：' + report['bluetooth'], '']
            for item in report['adapters']:
                lines += [item['interface'] + ' · ' + item['scope'], item['url'], '']
            lines += report['notes']
            report_box.insert('1.0', '\n'.join(lines))
        except (OSError, ValueError) as error:
            report_box.insert('1.0', '读取网络信息失败：' + str(error))
        report_box.configure(state='disabled')
        if sys.platform == 'win32':
            buttons = ttk.Frame(panel)
            buttons.grid(row=9, column=0, columnspan=3, sticky='w', pady=(10, 0))
            def open_setting(name):
                try:
                    os.startfile('ms-settings:' + name)
                except OSError as error:
                    messagebox.showerror('Windows 设置', str(error), parent=dialog)
            for label, name in [('网络设置', 'network-status'), ('蓝牙设置', 'bluetooth'), ('手机热点设置', 'network-mobilehotspot')]:
                ttk.Button(buttons, text=label, command=lambda setting=name: open_setting(setting)).pack(side='left', padx=(0, 8))

    def stop(self):
        if self.bluetooth_link is not None:
            self.bluetooth_link.close()
            self.bluetooth_link = None
        self.bluetooth_status = '未启用'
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

    def select_folder(self):
        from tkinter import filedialog, messagebox
        folder = filedialog.askdirectory(parent=self.root, title='选择允许控制端浏览和打开的文件夹')
        if not folder:
            return
        try:
            shared = SharedFiles(folder)
            save_port(self.settings_path, validate_port(self.port_text.get()), str(shared.root),
                      tls_cert=self.tls_cert.get(), tls_key=self.tls_key.get(), bluetooth=self.bluetooth_enabled.get(),
                      allow_input=self.input_enabled.get())
            if self.server is not None:
                self.server.set_shared_root(shared.root)
            self.folder_text.set(str(shared.root))
        except (OSError, ValueError) as error:
            messagebox.showerror('共享文件夹设置失败', str(error), parent=self.root)

    def clear_folder(self):
        from tkinter import messagebox
        try:
            save_port(self.settings_path, validate_port(self.port_text.get()), '',
                      tls_cert=self.tls_cert.get(), tls_key=self.tls_key.get(), bluetooth=self.bluetooth_enabled.get(),
                      allow_input=self.input_enabled.get())
            if self.server is not None:
                self.server.set_shared_root(None)
            self.folder_text.set('')
        except (OSError, ValueError) as error:
            messagebox.showerror('共享设置失败', str(error), parent=self.root)

    def close(self):
        if self.tray is not None:
            self.root.withdraw()
        else:
            self.root.iconify()

    def minimized(self, event):
        if event.widget == self.root and self.tray is not None and self.root.state() == 'iconic':
            self.root.withdraw()

    def poll_tray(self):
        if self.disposed:
            return
        try:
            action = self.tray_queue.get_nowait()
        except Empty:
            action = None
        if action == 'show':
            self.root.deiconify()
            self.root.lift()
        elif action == 'exit':
            self.request_exit()
        if not self.disposed:
            self.tray_job = self.root.after(150, self.poll_tray)

    def request_exit(self):
        from tkinter import messagebox
        if self.server is not None and not messagebox.askyesno(
                '退出随手控', '退出会停止遥控服务，是否退出？', parent=self.root):
            return
        self.dispose()

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        if self.tray_job is not None:
            self.root.after_cancel(self.tray_job)
        self.stop()
        if self.tray is not None:
            self.tray.stop()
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
        if sys.platform == 'win32':
            TrayIcon(lambda _: None, VERSION)
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        app = RemoteWindow(root, settings_path=Path(directory) / 'settings.json', port=port, tray_factory=None)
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
            office = app.server.presentations.call('state')
            assert isinstance(office['documents'], list)
            assert app.pair_code.get() == app.server.code
            app.stop()
            app.start()
            assert app.server.server_port == port
        finally:
            app.dispose()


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
