"""Windows desktop operations. Imported safely on other platforms for server tests."""
import ctypes
import hashlib

import psutil
from ctypes import wintypes
import sys

ACTIONS = {
    'page_previous': (0x21,), 'page_next': (0x22,),
    'window_next': (0x12, 0x09), 'window_previous': (0x12, 0x10, 0x09),
    'play_pause': (0xB3,), 'track_next': (0xB0,), 'track_previous': (0xB1,),
    'volume_up': (0xAF,), 'volume_down': (0xAE,), 'mute': (0xAD,),
    'present_start': (0x74,), 'present_exit': (0x1B,),
}

SHORTCUTS = {
    'enter': (0x0D,), 'tab': (0x09,), 'backspace': (0x08,), 'escape': (0x1B,),
    'space': (0x20,), 'left': (0x25,), 'up': (0x26,), 'right': (0x27,), 'down': (0x28,),
    'home': (0x24,), 'end': (0x23,), 'select_all': (0x11, 0x41), 'copy': (0x11, 0x43),
    'paste': (0x11, 0x56), 'undo': (0x11, 0x5A), 'redo': (0x11, 0x59), 'find': (0x11, 0x46),
}


class WindowsController:
    def __init__(self):
        if sys.platform != 'win32':
            raise RuntimeError('被控端需要在 Windows 10 / 11 的桌面会话中运行。')
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetWindow.restype = wintypes.HWND
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.PostMessageW.restype = wintypes.BOOL
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.IsIconic.argtypes = [wintypes.HWND]
        self.user32.IsZoomed.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.user32.EnumWindows.argtypes = [self.callback_type, wintypes.LPARAM]

        class MouseInput(ctypes.Structure):
            _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG),
                        ('mouseData', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                        ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

        class KeyboardInput(ctypes.Structure):
            _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD),
                        ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD),
                        ('dwExtraInfo', ctypes.c_size_t)]

        class HardwareInput(ctypes.Structure):
            _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]

        class InputUnion(ctypes.Union):
            _fields_ = [('ki', KeyboardInput), ('mi', MouseInput), ('hi', HardwareInput)]

        class Input(ctypes.Structure):
            _anonymous_ = ('value',)
            _fields_ = [('type', wintypes.DWORD), ('value', InputUnion)]

        self.Input, self.KeyboardInput, self.MouseInput = Input, KeyboardInput, MouseInput
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT

    def press(self, action):
        self._press_keys(ACTIONS[action])

    def _press_keys(self, keys):
        events = []
        for key in keys:
            events.append(self.Input(type=1, ki=self.KeyboardInput(wVk=key)))
        for key in reversed(keys):
            events.append(self.Input(type=1, ki=self.KeyboardInput(wVk=key, dwFlags=2)))
        inputs = (self.Input * len(events))(*events)
        if self.user32.SendInput(len(events), inputs, ctypes.sizeof(self.Input)) != len(events):
            # Always release modifiers if Windows rejected part of a chord.
            releases = [self.Input(type=1, ki=self.KeyboardInput(wVk=k, dwFlags=2)) for k in reversed(keys)]
            self.user32.SendInput(len(releases), (self.Input * len(releases))(*releases), ctypes.sizeof(self.Input))
            raise RuntimeError('Windows 拒绝了按键。请确认桌面已解锁，且目标程序未以管理员身份运行。')

    def windows(self):
        result = []
        foreground = self.user32.GetForegroundWindow()

        @self.callback_type
        def collect(hwnd, _):
            if not self.user32.IsWindowVisible(hwnd) or self.user32.GetWindow(hwnd, 4):
                return True
            length = self.user32.GetWindowTextLengthW(hwnd)
            if length:
                title = ctypes.create_unicode_buffer(length + 1)
                self.user32.GetWindowTextW(hwnd, title, length + 1)
                pid = wintypes.DWORD()
                self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                try:
                    process = psutil.Process(pid.value).name()
                except psutil.Error:
                    process = ''
                fingerprint = hashlib.sha256(f'{hwnd}:{pid.value}:{title.value}'.encode()).hexdigest()
                result.append({'id': str(hwnd), 'title': title.value, 'active': hwnd == foreground,
                               'process': process, 'fingerprint': fingerprint,
                               'minimized': bool(self.user32.IsIconic(hwnd)), 'maximized': bool(self.user32.IsZoomed(hwnd))})
            return True

        if not self.user32.EnumWindows(collect, 0):
            raise RuntimeError('无法读取 Windows 窗口列表。')
        return result

    def input(self, data):
        kind = data.get('kind')
        events = []
        if kind == 'move':
            dx, dy = data.get('dx'), data.get('dy')
            if any(type(v) is not int or not -500 <= v <= 500 for v in (dx, dy)):
                raise ValueError('鼠标移动范围无效。')
            events = [self.Input(type=0, mi=self.MouseInput(dx=dx, dy=dy, dwFlags=1))]
        elif kind == 'scroll':
            steps = data.get('steps')
            if type(steps) is not int or not -12 <= steps <= 12:
                raise ValueError('滚动幅度无效。')
            events = [self.Input(type=0, mi=self.MouseInput(mouseData=(steps * 120) & 0xffffffff, dwFlags=0x800))]
        elif kind == 'click':
            button = data.get('button')
            if button not in ('left', 'right', 'double'):
                raise ValueError('鼠标按键无效。')
            flags = (8, 16) if button == 'right' else (2, 4)
            for _ in range(2 if button == 'double' else 1):
                events += [self.Input(type=0, mi=self.MouseInput(dwFlags=flag)) for flag in flags]
        elif kind == 'text':
            text = data.get('text')
            if not isinstance(text, str) or not 1 <= len(text) <= 2000 or '\0' in text:
                raise ValueError('请输入 1 至 2000 字的文字。')
            raw = text.encode('utf-16-le')
            for index in range(0, len(raw), 2):
                unit = int.from_bytes(raw[index:index + 2], 'little')
                events += [self.Input(type=1, ki=self.KeyboardInput(wScan=unit, dwFlags=flag)) for flag in (4, 6)]
        elif kind == 'key':
            name = data.get('key')
            if not isinstance(name, str) or name not in SHORTCUTS:
                raise ValueError('不支持的快捷键。')
            return self._press_keys(SHORTCUTS[name])
        else:
            raise ValueError('不支持的输入操作。')
        inputs = (self.Input * len(events))(*events)
        if self.user32.SendInput(len(events), inputs, ctypes.sizeof(self.Input)) != len(events):
            if kind == 'click':
                releases = [self.Input(type=0, mi=self.MouseInput(dwFlags=flag)) for flag in (4, 16)]
                self.user32.SendInput(2, (self.Input * 2)(*releases), ctypes.sizeof(self.Input))
            raise RuntimeError('Windows 拒绝输入，请确认桌面已解锁，目标程序权限允许操作。')

    def window_state(self, window_id, fingerprint, state):
        record = next((item for item in self.windows() if item['id'] == window_id), None)
        if record is None or record['fingerprint'] != fingerprint:
            raise ValueError('窗口已变化，请刷新后重试。')
        states = {'minimize': 6, 'maximize': 3, 'restore': 9}
        if not isinstance(state, str) or state not in states:
            raise ValueError('窗口状态无效。')
        self.user32.ShowWindow(int(window_id), states[state])

    def activate(self, window_id):
        if window_id not in {window['id'] for window in self.windows()}:
            raise ValueError('窗口已关闭，请刷新窗口列表。')
        self._focus_window(int(window_id))

    def _focus_window(self, hwnd):
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)
        if self.user32.GetForegroundWindow() == hwnd:
            return
        # An Alt key event allows foreground activation under Windows focus rules.
        self._press_keys((0x12,))
        if not self.user32.SetForegroundWindow(hwnd):
            raise RuntimeError('Windows 阻止了窗口激活，请使用“切换窗口”，或在被控电脑上点击一次终端后重试。')

    def close_window(self, window_id, fingerprint):
        record = next((window for window in self.windows() if window['id'] == window_id), None)
        if record is None or record['fingerprint'] != fingerprint:
            raise ValueError('窗口已关闭或内容已变化，请刷新后再关闭。')
        if not self.user32.PostMessageW(int(window_id), 0x0010, 0, 0):
            raise RuntimeError('Windows 拒绝关闭此窗口，请检查目标程序权限。')

    def switch_tab(self, window_id, direction):
        if direction not in {'previous', 'next'}:
            raise ValueError('标签页切换方向无效。')
        record = next((window for window in self.windows() if window['id'] == window_id), None)
        if record is None:
            raise ValueError('窗口已关闭，请刷新。')
        self.activate(window_id)
        key = 0x75 if record['process'].lower() == 'powerpnt.exe' else 0x09
        keys = (0x11, key) if direction == 'next' else (0x11, 0x10, key)
        self._press_keys(keys)

    def focus_office_window(self, hwnd):
        root = self.user32.GetAncestor(hwnd, 2) or hwnd
        if not self.user32.IsWindow(root):
            raise ValueError('演示窗口已关闭。')
        self._focus_window(root)
