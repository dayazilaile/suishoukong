"""Windows desktop operations. Imported safely on other platforms for server tests."""
import ctypes
from ctypes import wintypes
import sys

ACTIONS = {
    'page_previous': (0x21,), 'page_next': (0x22,),
    'window_next': (0x12, 0x09), 'window_previous': (0x12, 0x10, 0x09),
    'play_pause': (0xB3,), 'track_next': (0xB0,), 'track_previous': (0xB1,),
    'volume_up': (0xAF,), 'volume_down': (0xAE,), 'mute': (0xAD,),
    'present_start': (0x74,), 'present_exit': (0x1B,),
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
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.IsIconic.argtypes = [wintypes.HWND]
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

        self.Input, self.KeyboardInput = Input, KeyboardInput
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
                result.append({'id': str(hwnd), 'title': title.value, 'active': hwnd == foreground})
            return True

        if not self.user32.EnumWindows(collect, 0):
            raise RuntimeError('无法读取 Windows 窗口列表。')
        return result

    def activate(self, window_id):
        if window_id not in {window['id'] for window in self.windows()}:
            raise ValueError('窗口已关闭，请刷新窗口列表。')
        hwnd = int(window_id)
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)
        if self.user32.GetForegroundWindow() == hwnd:
            return
        # An Alt key event allows foreground activation under Windows focus rules.
        self._press_keys((0x12,))
        if not self.user32.SetForegroundWindow(hwnd):
            raise RuntimeError('Windows 阻止了窗口激活，请使用“切换窗口”，或在被控电脑上点击一次终端后重试。')
