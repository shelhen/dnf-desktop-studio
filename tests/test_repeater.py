"""Deterministic checks for the local key repeater. No live input or client I/O."""
from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import repeater_service as rep, repeater_win32 as win


X, Z = ord("X"), ord("Z")


class FakeKeyboard:
    def __init__(self):
        self.game = 101
        self.hotkey = False
        self.events = []
        self.sent = []
        self.active = False

    def foreground(self):
        return self.game

    def hotkey_down(self, vk):
        return self.hotkey

    def changes(self, target, selected):
        self.active = True
        events, self.events = self.events, []
        return [(key, down) for key, down in events if key in selected or key == 0]

    def send(self, target, vk, down):
        self.sent.append((vk, down))
        return True

    def close(self):
        self.active = False


class RepeatTests(unittest.TestCase):
    def setUp(self):
        self.io = FakeKeyboard()
        self.rep = rep.RepeaterService(self.io)
        self.rep._start_if_needed = lambda: None
        self.step = self.rep._step
        self.rep.configure(enabled=True, interval_ms=40)

    def test_hold_repeats_until_physical_release_and_ignores_typematic(self):
        self.io.events = [(Z, True), (X, True)]
        self.step(0)
        self.assertEqual(self.rep.status()["held_count"], 1)
        self.io.events = [(X, True)]
        for tick in (.01, .021, .042, .063, .084):
            self.step(tick)
        self.assertEqual(self.io.sent, [(X, False), (X, True)] * 2)
        self.assertEqual(self.rep.status()["sent_count"], 2)
        self.io.events = [(X, False)]
        self.step(.106)
        self.step(.25)
        self.assertEqual(self.rep.status()["held_count"], 0)
        self.assertEqual(self.io.sent[4:], [(X, False)])

    def test_pause_finishes_own_down_only_in_same_game_window(self):
        for target, expected in ((101, [(X, False)]), (0, []), (102, [])):
            self.io.game = 101
            self.io.hotkey = False
            self.rep.configure(enabled=True)
            self.io.events = [(X, True)]
            for tick in (0, .021, .042):
                self.step(tick)
            self.assertEqual(self.io.sent[-1], (X, True))
            self.io.sent.clear()
            self.io.hotkey = True
            self.io.game = target
            self.step(.05)
            self.assertEqual(self.io.sent, expected)
            self.assertFalse(self.io.active)

    def test_multiple_keys_independent_no_duplicate_pickup(self):
        self.rep.configure(keys=["X", "z"], auto_pickup_pulse=True)
        self.io.events = [(X, True), (Z, True)]
        self.step(0)
        self.step(.021)
        self.step(.042)
        self.assertCountEqual(self.io.sent, [(X, False), (Z, False), (X, True), (Z, True)])
        self.io.events = [(X, False)]
        self.step(.05)
        self.assertEqual(self.io.sent[-1], (X, None))

    def test_lost_focus_device_or_target_change_discards_keys(self):
        self.io.events = [(X, True)]
        self.step(0)
        self.io.game = 0
        self.step(.021)
        self.assertFalse(self.io.active)
        self.assertFalse(self.rep.status()["foreground"])
        self.io.game = 101
        self.step(.08)
        self.io.events = [(X, True)]
        self.step(.10)
        self.io.game = 102
        self.step(.13)
        self.io.events = [(X, True), (0, False)]
        self.step(.15)
        self.step(.20)
        self.assertEqual(self.io.sent, [])
        self.assertEqual(self.rep.status()["held_count"], 0)

    def test_hotkey_pauses_all_globally_but_enables_only_in_game(self):
        self.rep.configure(auto_pickup_pulse=True)
        toggles = []
        self.rep.set_toggle_callback(toggles.append)
        self.io.hotkey = True
        self.step(0)
        self.step(.1)
        self.assertEqual(toggles, [False])
        self.assertFalse(self.rep.status()["auto_pickup_pulse"])
        self.io.game = 0
        self.io.hotkey = False
        self.step(.2)
        self.io.hotkey = True
        self.step(.3)
        self.io.game = 101
        self.step(.4)
        self.assertFalse(self.rep.status()["enabled"])
        self.io.hotkey = False
        self.step(.5)
        self.io.hotkey = True
        self.step(.6)
        self.assertTrue(self.rep.status()["enabled"])
        self.assertEqual(toggles, [False, True])
        self.assertFalse(self.rep.status()["auto_pickup_pulse"])
        self.assertEqual(self.io.sent, [])

    def test_empty_selection_does_not_rearm_x(self):
        self.rep.configure(keys=["F9", "?"], enabled=True)
        self.io.events = [(X, True)]
        self.step(0)
        self.assertFalse(self.rep.status()["enabled"])
        self.assertEqual(self.rep.status()["keys"], [])
        self.assertFalse(self.io.active)

    def test_errors_pause_both_modes_and_report_failure(self):
        self.rep.configure(auto_pickup_pulse=True)
        with patch.object(self.io, "send", side_effect=OSError("rejected")):
            self.step(0)
        st = self.rep.status()
        self.assertFalse(st["enabled"] or st["auto_pickup_pulse"] or st["foreground"])
        self.assertEqual(st["error"], "rejected")
        self.assertEqual(st["sent_count"], 0)
        self.rep.configure(enabled=True)
        self.assertEqual(self.rep.status()["error"], "")

    def test_foreground_race_and_stop_do_not_rearm(self):
        self.io.events = [(X, True)]
        self.step(0)
        with patch.object(self.io, "send", return_value=False):
            self.step(.021)
        self.assertFalse(self.io.active)
        self.assertEqual(self.rep.status()["held_count"], 0)
        self.rep.stop()
        self.rep.configure(enabled=True)
        self.step(.042)
        self.assertFalse(self.rep.status()["enabled"])
        self.assertEqual(self.io.sent, [])


class Win32Tests(unittest.TestCase):
    def test_registration_removed_on_close_and_failure_cleanup(self):
        actions = []

        def register(pointer, count, size):
            device = pointer._obj
            actions.append((device.flags, device.target))
            return True

        kb = win.DnfKeyboard()
        with patch.object(win, "_create", return_value=100), \
                patch.object(win, "_register", side_effect=register), \
                patch.object(win, "_destroy") as destroy:
            kb._start()
            kb.close()
            kb.close()
            self.assertEqual(actions, [(win._RIDEV_INPUTSINK | win._RIDEV_DEVNOTIFY, 100),
                                       (win._RIDEV_REMOVE, None)])
            destroy.assert_called_once_with(100)
            with patch.object(win, "_register", return_value=False), self.assertRaises(OSError):
                kb._start()
            self.assertEqual(destroy.call_count, 2)
            self.assertFalse(kb._hwnd)

    def test_only_dnf_accepted_with_full_handle_width(self):
        def pid(_hwnd, pointer):
            pointer._obj.value = 101
            return 1

        for name, expected in [("DNF.exe", 91), ("DOF.exe", 0), ("abcDNF.exe", 0)]:
            def image(_proc, _flags, path, _size):
                path.value = "C:\\fixture\\" + name
                return True
            with patch.object(win, "_foreground", return_value=91), \
                    patch.object(win, "_window_pid", side_effect=pid), \
                    patch.object(win, "_image", side_effect=image), \
                    patch.object(win, "_open", return_value=0x1FFFF0000), \
                    patch.object(win, "_close") as close:
                self.assertEqual(win.DnfKeyboard.foreground(), expected)
                close.assert_called_once_with(0x1FFFF0000)

    def test_raw_events_filtered_before_use(self):
        kb = win.DnfKeyboard()
        kb._hwnd = 100  # A fake window for this test only.
        queue = iter([(0, X, 0, 0), (9, X, 0, win._TAG), (9, Z, 0, 0),
                      (9, X, 0, 0), (9, X, 1, 0)])

        def peek(msg, *_args):
            row = next(queue, None)
            if row is None:
                return False
            msg._obj.message = win._WM_INPUT
            peek.row = row
            return True

        def read(_lp, _cmd, target, _size, _header):
            event = ctypes.cast(target, ctypes.POINTER(win._RawKey)).contents
            event.header.type = 1
            event.header.device, event.vk, event.flags, event.extra = peek.row
            return ctypes.sizeof(event)

        with patch.object(win, "_foreground", return_value=91), \
                patch.object(win, "_peek", side_effect=peek), \
                patch.object(win, "_read", side_effect=read), \
                patch.object(win, "_dispatch"):
            self.assertEqual(list(kb.changes(91, {X})), [(X, True), (X, False)])

    def test_scan_codes_failure_and_foreground_recheck(self):
        kb = win.DnfKeyboard()
        self.assertEqual(ctypes.sizeof(win._Input), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        with patch.object(kb, "foreground", return_value=91), \
                patch.object(win, "_map_vk", return_value=45), \
                patch.object(win, "_send", return_value=2) as send:
            self.assertFalse(kb.send(81, X, True))
            send.assert_not_called()
            self.assertTrue(kb.send(91, X, None))
            count, batch, size = send.call_args.args
            self.assertEqual((count, size), (2, ctypes.sizeof(win._Input)))
            self.assertEqual([key.data.key.flags for key in batch], [8, 10])
            self.assertEqual([key.data.key.extra for key in batch], [win._TAG] * 2)
            send.return_value = 0
            with self.assertRaises(OSError):
                kb.send(91, X, True)


class RepeaterTomlTests(unittest.TestCase):
    def test_empty_group_round_trip_and_failed_writes_preserve_original(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(rep, "load_config", return_value={"paths": {"client_dir": tmp}}):
            p = Path(tmp) / "DNF.toml"
            content = '\ufeff["项"]\r\n"连发按键组" = ["X"]\r\n# 留存\r\n'
            p.write_bytes(content.encode())
            rep.save_dnf_toml_assist({"client_repeater_keys": []})
            self.assertEqual(rep.read_dnf_toml_assist()["client_repeater_keys"], [])
            self.assertEqual(p.read_bytes(), content.replace('["X"]', '[]').encode())
            prior = p.read_bytes()
            with self.assertRaises(ValueError):
                rep.save_dnf_toml_assist({"client_repeater_keys": ['A"']})
            with patch.object(rep.os, "replace", side_effect=OSError), self.assertRaises(OSError):
                rep.save_dnf_toml_assist({"client_repeater_keys": ["X", "Z"]})
            self.assertEqual(p.read_bytes(), prior)
            self.assertEqual(list(Path(tmp).iterdir()), [p])
