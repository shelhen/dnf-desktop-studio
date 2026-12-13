"""Windows I/O for Studio's opt-in DNF keyboard repeater.

The worker owns its message-only window. It registers for raw input only while
the selected keys are armed and DNF is in front. No hooks or input logging.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import ntpath


class _Key(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", c.c_size_t)]


class _Mouse(c.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("extra", c.c_size_t)]


class _Data(c.Union):
    _fields_ = [("key", _Key), ("mouse", _Mouse)]


class _Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("data", _Data)]


class _Device(c.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD),
                ("target", w.HWND)]


class _Header(c.Structure):
    _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE),
                ("param", w.WPARAM)]


class _RawKey(c.Structure):
    _fields_ = [("header", _Header), ("scan", w.USHORT), ("flags", w.USHORT),
                ("reserved", w.USHORT), ("vk", w.USHORT), ("message", w.UINT),
                ("extra", w.ULONG)]


def _api(dll, name, ret, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, ret
    return fn


_user = c.WinDLL("user32", use_last_error=True)
_kernel = c.WinDLL("kernel32", use_last_error=True)
_foreground = _api(_user, "GetForegroundWindow", w.HWND)
_window_pid = _api(_user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
_open = _api(_kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_image = _api(_kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD,
              w.LPWSTR, c.POINTER(w.DWORD))
_close = _api(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
_key_state = _api(_user, "GetAsyncKeyState", w.SHORT, c.c_int)
_map_vk = _api(_user, "MapVirtualKeyW", w.UINT, w.UINT, w.UINT)
_send = _api(_user, "SendInput", w.UINT, w.UINT, c.POINTER(_Input), c.c_int)
_create = _api(_user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR,
               w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU,
               w.HINSTANCE, w.LPVOID)
_destroy = _api(_user, "DestroyWindow", w.BOOL, w.HWND)
_register = _api(_user, "RegisterRawInputDevices", w.BOOL, c.POINTER(_Device), w.UINT, w.UINT)
_read = _api(_user, "GetRawInputData", w.UINT, w.HANDLE, w.UINT, w.LPVOID,
             c.POINTER(w.UINT), w.UINT)
_peek = _api(_user, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
_dispatch = _api(_user, "DispatchMessageW", w.LPARAM, c.POINTER(w.MSG))

_TAG = 0x44445352
_SCANCODE, _KEYUP = 0x0008, 0x0002
_WM_INPUT, _WM_INPUT_DEVICE_CHANGE = 0xFF, 0xFE
_RIDEV_REMOVE, _RIDEV_INPUTSINK, _RIDEV_DEVNOTIFY = 1, 0x100, 0x2000
_RID_INPUT = 0x10000003


def _error(action: str) -> OSError:
    code = c.get_last_error()
    return OSError(f"{action}失败" + (f"（Windows {code}）" if code else ""))


class DnfKeyboard:
    def __init__(self):
        self._hwnd = 0

    @staticmethod
    def hotkey_down(vk: int) -> bool:
        return bool(_key_state(vk) & 0x8000)

    @staticmethod
    def foreground() -> int:
        """Return the foreground DNF window only. Unknown identity fails closed."""
        hwnd = _foreground()
        pid = w.DWORD()
        if not hwnd or not _window_pid(hwnd, c.byref(pid)) or not pid.value:
            return 0
        proc = _open(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not proc:
            return 0
        try:
            path = c.create_unicode_buffer(1024)
            size = w.DWORD(len(path))
            if _image(proc, 0, path, c.byref(size)) and ntpath.basename(path.value).lower() == "dnf.exe":
                return hwnd if _foreground() == hwnd else 0
        finally:
            _close(proc)
        return 0

    def _start(self) -> None:
        # HWND_MESSAGE creates a non-visual window on this worker's thread.
        self._hwnd = _create(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)
        if not self._hwnd:
            raise _error("创建连发窗口")
        device = _Device(1, 6, _RIDEV_INPUTSINK | _RIDEV_DEVNOTIFY, self._hwnd)
        if not _register(c.byref(device), 1, c.sizeof(device)):
            error = _error("启用键盘输入")
            _destroy(self._hwnd)
            self._hwnd = 0
            raise error

    def close(self) -> None:
        if self._hwnd:
            removal = _Device(1, 6, _RIDEV_REMOVE, None)
            _register(c.byref(removal), 1, c.sizeof(removal))
            _destroy(self._hwnd)
            self._hwnd = 0

    def changes(self, target: int, selected: set[int]):
        """Only expose selected physical make/break events in the current game."""
        if not self._hwnd:
            self._start()
        msg = w.MSG()
        while _peek(c.byref(msg), self._hwnd, 0, 0, 1):
            change = None
            try:
                if _foreground() != target:
                    return
                if msg.message == _WM_INPUT_DEVICE_CHANGE and msg.wParam == 2:
                    change = (0, False)  # Device removed, discard any held state.
                if msg.message == _WM_INPUT:
                    # Some providers return the complete RAWINPUT union, which
                    # is larger than its keyboard variant.
                    buf = c.create_string_buffer(64)
                    size = w.UINT(c.sizeof(buf))
                    copied = _read(msg.lParam, _RID_INPUT, buf, c.byref(size), c.sizeof(_Header))
                    if not c.sizeof(_RawKey) <= copied <= c.sizeof(buf):
                        raise _error("读取键盘状态")
                    raw = _RawKey.from_buffer(buf)
                    if (raw.header.type == 1 and raw.header.device and raw.extra != _TAG
                            and raw.vk in selected):
                        change = (raw.vk, not bool(raw.flags & 1))
            finally:
                _dispatch(c.byref(msg))
            if change is not None:
                yield change

    def send(self, target: int, vk: int, down: bool | None) -> bool:
        """None is an atomic pickup tap. Never start a new event after focus loss."""
        scan = _map_vk(vk, 0)
        if not scan:
            raise OSError("所选按键没有对应的扫描码")
        transitions = (True, False) if down is None else (down,)
        batch = (_Input * len(transitions))()
        for event, pressed in zip(batch, transitions):
            event.type = 1
            event.data.key = _Key(0, scan, _SCANCODE | (0 if pressed else _KEYUP), 0, _TAG)
        if not target or self.foreground() != target:
            return False
        c.set_last_error(0)
        sent = _send(len(batch), batch, c.sizeof(_Input))
        if sent != len(batch):
            error = _error("Windows 发送按键")
            if sent == 1 and self.foreground() == target:
                _send(1, c.byref(batch[1]), c.sizeof(_Input))
            raise error
        return True
