"""Unit tests for pcb_query and the query plumbing in main (no Altium
needed: the bridge and the Windows calls are faked).

Run from server/:  python -m unittest tests.test_pcb_query -v
"""
import asyncio
import ctypes
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pcb_query  # noqa: E402
from pcb_query import (area_text, bare_numbers, check, check_limit, check_rule_kind,  # noqa: E402
                       layer_arguments, nearest_note, rule_note, with_units)


class UnitsTest(unittest.TestCase):
    def test_values_are_written_in_both_units(self):
        mm, mil, found = with_units("IsVia And (HoleSize > 15mil) And (Size < 0.6mm)")
        self.assertEqual(mm, "IsVia And (HoleSize > 0.381) And (Size < 0.6)")
        self.assertEqual(mil, "IsVia And (HoleSize > 15) And (Size < 23.622047)")
        self.assertEqual(found, ["15mil", "0.6mm"])

    def test_names_and_bare_numbers_are_left_alone(self):
        e = "InNet('5V_MM') And InComponent('U12') And (Width > 6)"
        self.assertEqual(with_units(e)[:2], (e, e))
        self.assertEqual(bare_numbers(e), ["6"])
        self.assertEqual(bare_numbers("IsTrack And (Width > 6mil)"), [])

    def test_only_lengths_are_warned_about(self):
        self.assertEqual(bare_numbers("IsComponent And (Rotation = 90)"), [])
        self.assertEqual(bare_numbers("IsArc And (StartAngle >= 45) And (Radius < 20)"), ["20"])
        self.assertEqual(bare_numbers("IsVia And (X = 100) And (HoleSize <= 0.3)"), ["100", "0.3"])
        self.assertEqual(bare_numbers("IsComponent And (Name = '1')"), [])

    def test_other_units(self):
        self.assertEqual(with_units("(Width > 1in)")[0], "(Width > 25.4)")
        self.assertEqual(with_units("(Width > 100um)")[1], "(Width > 3.937008)")

    def test_quoted_text_is_left_alone(self):
        e = "IsComponent And (Comment = 'CAP 4.7uF 10V 0603 2.2mm') And (Height > 1mm)"
        mm, mil, found = with_units(e)
        self.assertEqual(mm, "IsComponent And (Comment = 'CAP 4.7uF 10V 0603 2.2mm') And (Height > 1)")
        self.assertEqual(mil, "IsComponent And (Comment = 'CAP 4.7uF 10V 0603 2.2mm') And (Height > 39.370079)")
        self.assertEqual(found, ["1mm"])
        # an unclosed quote runs to the end
        self.assertEqual(with_units("(Width > 6mil) Or (Name = '2mm")[1], "(Width > 6) Or (Name = '2mm")
        self.assertEqual(bare_numbers("IsComponent And (Comment = 'Width > 6')"), [])


class CheckTest(unittest.TestCase):
    def test_rejected(self):
        self.assertIn("empty", check("  "))
        self.assertIn("quote", check('InNet("GND")'))
        self.assertIn("dot", check("IsVia And (HoleSize > 0,3)"))
        self.assertEqual(check("IsVia And InNet('GND')"), "")

    def test_commas_in_quoted_names(self):
        self.assertEqual(check("IsPad And InNet('D0,1')"), "")
        self.assertIn("dot", check("InNet('D0,1') And (Width > 0,2)"))

    def test_limit(self):
        for ok in (0, 1, 200, 1_000_000):
            self.assertEqual(check_limit(ok), "")
        for bad in (-1, 1_000_001, 2 ** 31):
            self.assertIn("from 0 to 1,000,000", check_limit(bad))
        for bad in (2.5, "10", True, None):
            self.assertIn("whole number", check_limit(bad))

    def test_position_is_refused(self):
        self.assertIn("area", check("IsVia And (X > 74.9mm)"))
        self.assertIn("area", check("IsVia And (y=800mil)"))
        # names and other properties that end in X or Y are fine
        self.assertEqual(check("InNet('X') And IsPad And (HoleSize > 1mm)"), "")
        self.assertEqual(check("InComponent('Y') And (SizeX > 1mm)"), "")

    def test_function_arguments_may_have_commas(self):
        self.assertEqual(check("IsVia And InRegionAbsolute(100,200,300,400)"), "")
        self.assertEqual(check("IsVia And InRegion(1,2,3,4)"), "")
        self.assertIn("dot", check("IsVia And(HoleSize > 0,3)"))
        self.assertIn("dot", check("Not (Size < 0,4)"))
        self.assertIn("dot", check("IsVia Or (Size < 1,5)"))


class AreaTest(unittest.TestCase):
    def test_area(self):
        self.assertEqual(area_text(None), ("", ""))
        self.assertEqual(area_text([10, 20, 0, 5]), ("0|50000|100000|200000", ""))
        self.assertEqual(area_text([0, 0, 1, 1], "mm")[0], "0|0|393701|393701")
        self.assertIn("x1", area_text([1, 2, 3])[1])
        self.assertIn("unit", area_text([1, 2, 3, 4], "inch")[1])

    def test_whole_board_box_is_clamped(self):
        # past about 214,748 mil the bridge's StrToInt overflows
        self.assertEqual(area_text([-1e6, -1e6, 1e6, 1e6]),
                         ("-1000000000|-1000000000|1000000000|1000000000", ""))
        self.assertEqual(area_text([-5000, 0, 5000, 1e9], "mm")[0], "-1000000000|0|1000000000|1000000000")
        self.assertIn("no size", area_text([1, 1, 1, 5])[1])
        self.assertIn("[x1, y1, x2, y2]", area_text([1, "a", 2, 3])[1])
        self.assertIn("[x1, y1, x2, y2]", area_text("1,2,3,4")[1])


class LayerArgumentsTest(unittest.TestCase):
    def test_layer_arguments_are_written_in_one_form(self):
        self.assertEqual(layer_arguments("onlayer ( 'Mid Layer 1' ) And ExistsOnLayer('Mechanical 17')"),
                         "onlayer('Mid Layer 1') And ExistsOnLayer('Mechanical 17')")
        self.assertEqual(layer_arguments("IsTrack And (Layer='Top Layer') Or (Layer<>'Bottom Layer')"),
                         "IsTrack And (Layer = 'Top Layer') Or (Layer <> 'Bottom Layer')")

    def test_other_quoted_text_is_left_alone(self):
        e = "InNet('Mid Layer 1') And InComponent('Top Layer') And (Name = 'Bottom Layer')"
        self.assertEqual(layer_arguments(e), e)


class RuleKindTest(unittest.TestCase):
    def test_pairs_and_single_objects(self):
        self.assertEqual(check_rule_kind("clearance", "IsVia"), "")
        self.assertIn("give object_b", check_rule_kind("clearance", " "))
        self.assertEqual(check_rule_kind("width", ""), "")
        self.assertIn("leave object_b empty", check_rule_kind("hole_size", "IsVia"))
        self.assertIn("unknown rule_kind", check_rule_kind("colour", ""))
        for kind in pcb_query.UNARY_RULE_KINDS:
            self.assertIn(kind, pcb_query.RULE_KINDS)

    def test_notes(self):
        self.assertEqual(rule_note("clearance", {"rule": "Clearance", "enabled": True}), "")
        self.assertIn("disabled", rule_note("clearance", {"rule": "Clearance", "enabled": False}))
        same = {"rule": "", "object_a": {"net": "GND"}, "object_b": {"net": "GND"}}
        self.assertIn("Different Nets Only", rule_note("clearance", same))
        other = {"rule": "", "object_a": {"net": "GND"}, "object_b": {"net": "VCC"}}
        self.assertEqual(rule_note("clearance", other), "No clearance rule applies to this pair.")
        self.assertEqual(rule_note("width", {"rule": "", "object_a": {"net": "GND"}}),
                         "No width rule applies to this object.")

    def test_nearest_note(self):
        self.assertEqual(nearest_note({"rule": "Clearance"}), "")
        note = nearest_note({"object_b_nearest_of": 2})
        self.assertIn("object_b matched 2 objects", note)
        self.assertIn("nearest to object_a", note)
        self.assertIn("regions it poured", note)
        self.assertIn("object_a matched 4", nearest_note({"object_a_nearest_of": 4}))


class FakeUser32:
    """EnumWindows over a set of windows; records whose text was asked for."""
    def __init__(self, windows):
        self.windows = windows  # hwnd -> (class, process, text)
        self.asked = []

    def EnumWindows(self, cb, _):
        for h in self.windows:
            cb(h, 0)
        return True

    def IsWindowVisible(self, h):
        return True


class MessageBoxTest(unittest.TestCase):
    def test_text_is_read_from_altium_windows_only(self):
        user32 = FakeUser32({1: ("TMessageForm", "other.exe", "Error"), 2: ("TMessageForm", "X2.EXE", "Error"),
                             3: ("TMessageForm", "X2.EXE", "Information")})

        def text(h):
            user32.asked.append(h)
            return user32.windows[h][2]
        with mock.patch.object(pcb_query.ctypes, "windll", mock.Mock(user32=user32)), \
                mock.patch.object(pcb_query, "_cls", lambda h: user32.windows[h][0]), \
                mock.patch.object(pcb_query, "_process_name", lambda h: user32.windows[h][1]), \
                mock.patch.object(pcb_query, "_text", text):
            self.assertEqual(pcb_query._message_boxes("Error"), [2])
        self.assertEqual(user32.asked, [2, 3])


class FakeLock:
    def __init__(self):
        self.held = False

    async def acquire(self, timeout):
        self.held = True
        return True

    def release(self):
        self.held = False


class WatchedCommandTest(unittest.TestCase):
    """A command its watcher gives up on is stopped while the locks are held."""

    def run_watched(self, script, watcher):
        import main
        bridge = main.AltiumBridge.__new__(main.AltiumBridge)
        bridge._command_lock = asyncio.Lock()
        bridge._exchange_lock = FakeLock()
        stops = []

        async def ensure_paths(need_script=True):
            return None

        async def stop():
            stops.append(bridge._exchange_lock.held)

        bridge.ensure_paths = ensure_paths
        bridge._execute_command_locked = lambda command, params, timeout, picked_up=None: script(picked_up)
        bridge.stop_script_debugger = stop
        bridge.STOP_SETTLE = 0
        with mock.patch.object(main.sandbox, "altium_hung", lambda: False):
            response = asyncio.run(bridge.execute_command("query_objects", {}, watcher=watcher))
        return response, stops, bridge

    def test_executor_keeps_its_event_apart_from_the_start_flag(self):
        # _execute_command_locked also keeps a local "started" (did the bridge
        # start); the event it sets must be another name, or every command
        # without a watcher fails on bool.set()
        import inspect
        import main
        source = inspect.getsource(main.AltiumBridge._execute_command_locked)
        self.assertIn("picked_up: Optional[asyncio.Event] = None", source)
        self.assertNotRegex(source, r"\bpicked_up\s*=[^=]")

    def test_abort_stops_the_script_with_the_lock_held(self):
        async def never(started):
            started.set()
            await asyncio.sleep(60)

        async def watcher(abort):
            await asyncio.sleep(0.01)
            abort.set()
            await asyncio.sleep(60)

        response, stops, bridge = self.run_watched(never, watcher)
        self.assertTrue(response["aborted"])
        self.assertFalse(response["success"])
        self.assertEqual(stops, [True])
        self.assertFalse(bridge._exchange_lock.held)

    def test_answer_wins_and_nothing_is_stopped(self):
        async def answer(started):
            started.set()
            return {"success": True, "result": {"matched": 0}}

        async def watcher(abort):
            await asyncio.sleep(60)

        response, stops, _ = self.run_watched(answer, watcher)
        self.assertEqual(response, {"success": True, "result": {"matched": 0}})
        self.assertEqual(stops, [])

    def test_watcher_waits_until_the_request_is_picked_up(self):
        # An Error box before the bridge picks the request up (a refused
        # launch, say) is not the command's: the watcher is not running yet
        watched = []

        async def not_started(started):
            await asyncio.sleep(0.05)
            return {"success": False, "error": "Altium did not start the command (not executed)."}

        async def watcher(abort):
            watched.append(True)
            abort.set()

        response, stops, _ = self.run_watched(not_started, watcher)
        self.assertEqual(watched, [])
        self.assertNotIn("aborted", response)
        self.assertEqual(stops, [])


def message_box_off_screen(text, title):
    """A real OK/Cancel message box, moved past the edge of the desktop before
    Windows shows it, so that running the tests flashes nothing. Returns the
    button pressed."""
    user32 = ctypes.WinDLL("user32")
    hook_proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hook_proc, ctypes.c_void_p, ctypes.c_uint]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]

    @hook_proc
    def moved(code, hwnd, _):
        if code == 5:  # HCBT_ACTIVATE: created and placed, not shown yet
            user32.SetWindowPos(hwnd, None, -32000, -32000, 0, 0, 0x15)  # no size, z-order or activation
        return 0

    hook = user32.SetWindowsHookExW(5, moved, None, ctypes.windll.kernel32.GetCurrentThreadId())  # WH_CBT
    try:
        return user32.MessageBoxW(None, text, title, 0x11)
    finally:
        user32.UnhookWindowsHookEx(hook)


@unittest.skipUnless(os.name == "nt", "message boxes are Windows'")
class ErrorDialogTest(unittest.TestCase):
    def test_box_is_answered_in_any_windows_language(self):
        # A box like Altium's, put up by this process: its buttons carry the
        # names this Windows gives them
        answers = []
        box = threading.Thread(target=lambda: answers.append(message_box_off_screen(
            "( expected\r\n at Line:2, Char:68.\r\n\r\nContinue execution?", "X2 test")), daemon=True)

        async def answer():
            errors, abort = [], asyncio.Event()
            watcher = asyncio.create_task(pcb_query.watch_errors(errors, abort))
            for _ in range(50):
                await asyncio.sleep(0.1)
                if errors and not box.is_alive():
                    break
            watcher.cancel()
            return errors, abort.is_set()

        with mock.patch.object(pcb_query, "_process_name", lambda h: "X2.EXE"):
            box.start()
            errors, aborted = asyncio.run(answer())
        self.assertEqual(errors, ["( expected at Line:2, Char:68."])
        self.assertEqual(answers, [1])  # IDOK
        self.assertFalse(aborted)


class RunQueryTest(unittest.TestCase):
    def run_query(self, replies, dialog=None):
        import main
        calls = []

        async def fake(command, params, timeout=None, watcher=None):
            calls.append(command)
            if watcher is not None:
                await watcher(asyncio.Event())
            return replies[command]

        async def watch_errors(errors, abort):
            # the dialogs Altium raised while the command ran
            errors.extend(dialog or [])

        with mock.patch.object(main.altium_bridge, "execute_command", fake), \
                mock.patch.object(pcb_query, "watch_errors", watch_errors):
            result = asyncio.run(main._run_query("query_objects", {"board_path": "b.PcbDoc"}))
        return result, calls

    def test_stopped_query_takes_the_temporary_rule_off(self):
        replies = {"query_objects": {"success": False, "aborted": True, "error": "stopped"},
                   "query_restore": {"success": True, "result": {"success": True, "restored": True}}}
        (result, error), calls = self.run_query(replies, dialog=["Undeclared identifier: InPad"])
        self.assertIsNone(result)
        self.assertIn("Undeclared identifier: InPad", error)
        self.assertEqual(calls, ["query_objects", "query_restore"])

    def test_plain_answer(self):
        replies = {"query_objects": {"success": True, "result": {"matched": 3}}}
        (result, error), calls = self.run_query(replies)
        self.assertEqual((result, error), ({"matched": 3}, ""))
        self.assertEqual(calls, ["query_objects"])


if __name__ == "__main__":
    unittest.main()
