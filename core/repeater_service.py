"""
Windows native DNF Keyboard Combo Repeater, Auto-Pickup Pulse, & DNF.toml Assist Manager.
- Uses low-level Win32 GetAsyncKeyState + SendInput (hardware scan codes).
- STRICTLY checks foreground process == DNF.exe before injecting any keypress, so it never
  interferes with browsers, editors, or desktop apps.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

from .config import load_config

# Win32 SendInput structures
INPUT_KEYBOARD = 1
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_KEYUP = 0x0002

VK_MAP: Dict[str, int] = {
    "X": 0x58, "Z": 0x5A, "C": 0x43, "V": 0x56,
    "A": 0x41, "S": 0x53, "D": 0x44, "F": 0x46, "G": 0x47, "H": 0x48,
    "Q": 0x51, "W": 0x57, "E": 0x45, "R": 0x52, "T": 0x54, "Y": 0x59,
    "SPACE": 0x20,
    "F8": 0x77, "F9": 0x78, "F10": 0x79, "PAUSE": 0x13,
}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def get_foreground_exe_name() -> str:
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        sz = wintypes.DWORD(260)
        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
            return Path(buf.value).name.lower()
    finally:
        _kernel32.CloseHandle(hproc)
    return ""


def _send_scan_tap(vk: int, hold_sec: float = 0.012) -> None:
    scan = _user32.MapVirtualKeyW(vk, 0)
    extra = ctypes.c_ulong(0)
    inp_down = INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=scan, dwFlags=KEYEVENTF_SCANCODE, time=0, dwExtraInfo=ctypes.pointer(extra))),
    )
    inp_up = INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=scan, dwFlags=KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=ctypes.pointer(extra))),
    )
    _user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(INPUT))
    time.sleep(hold_sec)
    _user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT))


class RepeaterService:
    """Thread-safe DNF-only keyboard combo repeater & rapid pickup pulse."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._enabled = False
        self._auto_pickup_pulse = False
        self._keys: Set[str] = {"X"}
        self._interval_ms: int = 45
        self._hotkey: str = "F9"
        self._stop_evt = threading.Event()
        self._on_toggle_cb: Optional[Callable[[bool], None]] = None
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def set_toggle_callback(self, cb: Optional[Callable[[bool], None]]) -> None:
        self._on_toggle_cb = cb

    def stop(self) -> None:
        """Release this console's background key loop when its window closes."""
        with self._lock:
            self._enabled = False
            self._auto_pickup_pulse = False
            self._on_toggle_cb = None
            self._stop_evt.set()

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        keys: Optional[List[str]] = None,
        interval_ms: Optional[int] = None,
        hotkey: Optional[str] = None,
        auto_pickup_pulse: Optional[bool] = None,
    ) -> Dict[str, object]:
        with self._lock:
            if enabled is not None:
                self._enabled = bool(enabled)
            if keys is not None:
                self._keys = {k.upper() for k in keys if k.upper() in VK_MAP}
            if interval_ms is not None:
                self._interval_ms = max(20, min(300, int(interval_ms)))
            if hotkey is not None and hotkey.upper() in VK_MAP:
                self._hotkey = hotkey.upper()
            if auto_pickup_pulse is not None:
                self._auto_pickup_pulse = bool(auto_pickup_pulse)
            return self.status()

    def status(self) -> Dict[str, object]:
        return {
            "enabled": self._enabled,
            "keys": sorted(self._keys),
            "interval_ms": self._interval_ms,
            "hotkey": self._hotkey,
            "auto_pickup_pulse": self._auto_pickup_pulse,
        }

    def _loop(self) -> None:
        prev_hk_down = False
        last_pulse = 0.0
        while not self._stop_evt.is_set():
            with self._lock:
                enabled = self._enabled
                keys = list(self._keys)
                interval_s = self._interval_ms / 1000.0
                hk_vk = VK_MAP.get(self._hotkey, 0x78)
                pickup_pulse = self._auto_pickup_pulse

            # Global hotkey edge detect (F9 / F10 / Pause)
            hk_down = bool(_user32.GetAsyncKeyState(hk_vk) & 0x8000)
            if hk_down and not prev_hk_down:
                with self._lock:
                    self._enabled = not self._enabled
                    new_state = self._enabled
                if self._on_toggle_cb:
                    try:
                        self._on_toggle_cb(new_state)
                    except Exception:
                        pass
            prev_hk_down = hk_down

            if not enabled and not pickup_pulse:
                time.sleep(0.03)
                continue

            # Only fire while DNF.exe is active foreground window!
            exe = get_foreground_exe_name()
            if exe not in ("dnf.exe", "dof.exe"):
                time.sleep(0.06)
                continue

            fired = False
            if enabled:
                for k in keys:
                    vk = VK_MAP.get(k)
                    if vk and (_user32.GetAsyncKeyState(vk) & 0x8000):
                        _send_scan_tap(vk, hold_sec=0.010)
                        fired = True

            if pickup_pulse:
                now = time.time()
                if now - last_pulse >= 0.09:
                    _send_scan_tap(VK_MAP["X"], hold_sec=0.008)
                    last_pulse = now
                    fired = True

            time.sleep(interval_s if fired else 0.015)


# ---- DNF.toml Native Client Assist Config Helper ----

def read_dnf_toml_assist() -> Dict[str, object]:
    p = Path(load_config()["paths"]["client_dir"]) / "DNF.toml"
    if not p.exists():
        return {}
    txt = p.read_text(encoding="utf-8", errors="ignore")

    def _get_int(key: str, default: int = 0) -> int:
        m = re.search(rf'"{re.escape(key)}"\s*=\s*(-?\d+)', txt)
        return int(m.group(1)) if m else default

    m_keys = re.search(r'"连发按键组"\s*=\s*\[([^\]]*)\]', txt)
    rep_keys = re.findall(r'"([^"]+)"', m_keys.group(1)) if m_keys else ["X"]

    return {
        "exists": True,
        "path": str(p),
        "sss_score": _get_int("SSS评分开关", 1),
        "local_gm": _get_int("本地GM开关", 1),
        "epic_flash": _get_int("闪光开关", 1),
        "pickup_mode": _get_int("拾取模式", 0),
        "auto_flip_top": _get_int("上", 1),
        "auto_flip_bottom": _get_int("下", 0),
        "client_repeater_keys": rep_keys,
    }


def save_dnf_toml_assist(opts: Dict[str, object]) -> str:
    p = Path(load_config()["paths"]["client_dir"]) / "DNF.toml"
    if not p.exists():
        raise FileNotFoundError(f"未找到客户端 DNF.toml：{p}")
    txt = p.read_text(encoding="utf-8", errors="ignore")

    def _set_int(content: str, key: str, val: int) -> str:
        pat = rf'("{re.escape(key)}"\s*=\s*)-?\d+'
        if re.search(pat, content):
            return re.sub(pat, rf"\g<1>{int(val)}", content, count=1)
        return content

    if "sss_score" in opts:
        txt = _set_int(txt, "SSS评分开关", int(opts["sss_score"]))
    if "local_gm" in opts:
        txt = _set_int(txt, "本地GM开关", int(opts["local_gm"]))
    if "epic_flash" in opts:
        txt = _set_int(txt, "闪光开关", int(opts["epic_flash"]))
    if "pickup_mode" in opts:
        txt = _set_int(txt, "拾取模式", int(opts["pickup_mode"]))
    if "auto_flip_top" in opts:
        txt = _set_int(txt, "上", int(opts["auto_flip_top"]))
    if "auto_flip_bottom" in opts:
        txt = _set_int(txt, "下", int(opts["auto_flip_bottom"]))
    if "client_repeater_keys" in opts:
        klist = [str(k).upper() for k in (opts["client_repeater_keys"] or ["X"])]
        arr_str = ", ".join(f'"{k}"' for k in klist)
        txt = re.sub(r'("连发按键组"\s*=\s*)\[[^\]]*\]', rf'\g<1>[{arr_str}]', txt, count=1)

    p.write_text(txt, encoding="utf-8")
    return "已写入客户端 DNF.toml（重启游戏客户端生效）"


repeater_service = RepeaterService()
