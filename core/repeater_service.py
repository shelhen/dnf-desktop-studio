"""DNF-only held-key repeat, automatic pickup and client configuration."""
from __future__ import annotations

import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import load_config
from .repeater_win32 import DnfKeyboard

KEY_ROWS = ("QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM")
KEY_CODES = {key: ord(key) for row in KEY_ROWS for key in row}
KEY_CODES["SPACE"] = 0x20
HOTKEYS = {"F8": 0x77, "F9": 0x78, "F10": 0x79, "PAUSE": 0x13}
_X = KEY_CODES["X"]


class RepeaterService:
    """All Windows I/O and the held state live on one worker thread."""

    def __init__(self, keyboard=None) -> None:
        self._keyboard = keyboard or DnfKeyboard()
        self._lock = threading.RLock()
        self._enabled = self._auto_pickup_pulse = False
        self._keys = {"X"}
        self._interval_ms = 45
        self._hotkey = "F9"
        self._hotkey_down = False
        self._stop_evt = threading.Event()
        self._on_toggle_cb: Optional[Callable[[bool], None]] = None
        self._thread: threading.Thread | None = None
        self._target = 0
        self._sent = 0
        self._error = ""
        # vk -> (next transition time, whether to send a key-down).
        # Only selected keys currently held are present, never a key history.
        self._held: dict[int, tuple[float, bool]] = {}
        self._pressed: set[int] = set()
        self._next_pickup = 0.0

    def _start_if_needed(self) -> None:
        if self._thread is None and not self._stop_evt.is_set():
            self._thread = threading.Thread(target=self._loop, name="DNF Repeater", daemon=True)
            self._thread.start()

    def set_toggle_callback(self, cb: Optional[Callable[[bool], None]]) -> None:
        with self._lock:
            self._on_toggle_cb = cb
            if cb is not None:
                self._start_if_needed()

    def stop(self) -> None:
        """Synchronous shutdown so the worker can release its own native window."""
        with self._lock:
            self._enabled = self._auto_pickup_pulse = False
            self._on_toggle_cb = None
            self._stop_evt.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)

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
            if self._stop_evt.is_set():
                return self.status()
            was_active = self._enabled or self._auto_pickup_pulse
            if keys is not None:
                self._keys = {k.upper() for k in keys if k.upper() in KEY_CODES}
            if interval_ms is not None:
                self._interval_ms = max(25, min(180, int(interval_ms)))
            if hotkey is not None and hotkey.upper() in HOTKEYS:
                self._hotkey = hotkey.upper()
            if enabled is not None:
                self._enabled = bool(enabled)
            if not self._keys:
                self._enabled = False
            if auto_pickup_pulse is not None:
                self._auto_pickup_pulse = bool(auto_pickup_pulse)
            if self._enabled or self._auto_pickup_pulse:
                if not was_active:
                    self._sent = 0
                self._error = ""
                self._start_if_needed()
            return self.status()

    def status(self) -> Dict[str, object]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "keys": sorted(self._keys),
                "interval_ms": self._interval_ms,
                "hotkey": self._hotkey,
                "auto_pickup_pulse": self._auto_pickup_pulse,
                "foreground": bool(self._target),
                "held_count": len(self._held),
                "sent_count": self._sent,
                "error": self._error,
            }

    def _reset(self) -> None:
        self._target = 0
        self._held.clear()
        self._pressed.clear()
        self._next_pickup = 0.0
        self._keyboard.close()

    def _finish_pressed(self) -> None:
        # A hardware break can race the last synthetic down. Pair any down
        # still outstanding on release, device removal, cancellation or exit.
        # The native send checks the foreground again before each event.
        for vk in self._pressed.difference(self._held):
            self._pressed.remove(vk)
            if self._target and self._keyboard.foreground() == self._target:
                self._keyboard.send(self._target, vk, False)

    def _check_hotkey(self) -> bool:
        down = self._keyboard.hotkey_down(HOTKEYS[self._hotkey])
        edge = down and not self._hotkey_down
        self._hotkey_down = down
        if edge:
            if self._enabled or self._auto_pickup_pulse:
                self._enabled = self._auto_pickup_pulse = False
                return True
            if self._keys and self._keyboard.foreground():
                self._enabled = True
                self._sent = 0
                self._error = ""
                return True
        return False

    def _tick(self, now: float) -> float:
        if not self._enabled and not self._auto_pickup_pulse:
            self._held.clear()
            self._finish_pressed()
            self._reset()
            return 0.025
        target = self._keyboard.foreground()
        if target != self._target:
            self._reset()
            self._target = target
        if not target:
            return 0.025

        interval = self._interval_ms / 1000.0
        hold = min(0.020, interval / 2)
        if self._enabled:
            selected = {KEY_CODES[k] for k in self._keys}
            for vk in self._held.keys() - selected:
                del self._held[vk]
            for vk, down in self._keyboard.changes(target, selected):
                if not vk:
                    self._held.clear()
                elif down:
                    # The real key already sent the initial down. Repeated OS
                    # make events cannot reset the per-key clock.
                    self._held.setdefault(vk, (now + hold, False))
                else:
                    self._held.pop(vk, None)
            self._finish_pressed()
            for vk, (due, down) in self._held.items():
                if now < due:
                    continue
                if not self._keyboard.send(target, vk, down):
                    self._reset()
                    return 0.025
                if down:
                    self._sent += 1
                    self._pressed.add(vk)
                else:
                    self._pressed.discard(vk)
                self._held[vk] = (now + (hold if down else interval - hold), not down)
        else:
            self._held.clear()
            self._finish_pressed()
            self._keyboard.close()

        if self._auto_pickup_pulse and _X not in self._held and now >= self._next_pickup:
            if not self._keyboard.send(target, _X, None):
                self._reset()
                return 0.025
            self._next_pickup = now + 0.090
            self._sent += 1
        return 0.003 if self._held else 0.008

    def _step(self, now: float) -> float:
        with self._lock:
            if self._stop_evt.is_set():
                return 0.0
            try:
                changed = self._check_hotkey()
                delay = self._tick(now)
            except Exception as exc:
                self._enabled = self._auto_pickup_pulse = False
                self._error = str(exc) or "连发输入不可用"
                self._reset()
                changed = True
                delay = 0.2
            callback = self._on_toggle_cb if changed else None
            enabled = self._enabled
        if callback:
            try:
                callback(enabled)
            except RuntimeError:  # Qt may already have destroyed the owning tab.
                pass
        return delay

    def _loop(self) -> None:
        try:
            while not self._stop_evt.is_set():
                time.sleep(self._step(time.monotonic()))
        finally:
            with self._lock:
                try:
                    self._held.clear()
                    self._finish_pressed()
                except OSError as exc:
                    self._error = str(exc)
                finally:
                    self._reset()


# ---- DNF.toml Native Client Assist Config Helper ----

def read_dnf_toml_assist() -> Dict[str, object]:
    p = Path(load_config()["paths"]["client_dir"]) / "DNF.toml"
    if not p.exists():
        return {}
    txt = p.read_bytes().decode("utf-8")

    def _get_int(key: str, default: int = 0) -> int:
        m = re.search(rf'"{re.escape(key)}"\s*=\s*(-?\d+)', txt)
        return int(m.group(1)) if m else default

    m_keys = re.search(r'"连发按键组"\s*=\s*\[([^\]]*)\]', txt)
    rep_keys = re.findall(r'"([^"]+)"', m_keys.group(1)) if m_keys else []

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
    original = p.read_bytes()
    txt = original.decode("utf-8")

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
        klist = [str(k).strip().upper() for k in opts["client_repeater_keys"]]
        if any(not re.fullmatch(r"[A-Z0-9_]{1,16}", key) for key in klist):
            raise ValueError("连发键名格式有误，请使用字母或数字，以逗号分隔")
        arr_str = ", ".join(f'"{k}"' for k in dict.fromkeys(klist))
        txt, count = re.subn(r'("连发按键组"\s*=\s*)\[[^\]]*\]', rf'\g<1>[{arr_str}]', txt, count=1)
        if not count and klist:
            raise ValueError("该版本的 DNF.toml 未提供连发按键组")

    # Keep the original BOM and line endings. A failed write must leave a
    # complete file in place so the client can still start.
    if txt.encode("utf-8") != original:
        with tempfile.NamedTemporaryFile(dir=p.parent, prefix=".dds-", delete=False) as f:
            tmp = Path(f.name)
        try:
            tmp.write_bytes(txt.encode("utf-8"))
            if p.read_bytes() != original:
                raise ValueError("配置已更改，请重新读取后再试")
            os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)
    return "已写入客户端 DNF.toml（重启游戏客户端生效）"


repeater_service = RepeaterService()
