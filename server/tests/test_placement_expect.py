"""The expect_* checks of set_component_position, move_components and
place_components (no Altium needed: the bridge is faked).

A move given with where the caller believes the part is must be refused, with
nothing sent to Altium that moves anything, when the part is elsewhere; a
move without expectations must send exactly the command it always sent.

Run from server/:  python -m unittest tests.test_placement_expect -v
"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import main  # noqa: E402

MOVES = ("set_component_position", "move_components", "place_components")


def k_line(designator, x, y, rotation=0, layer="Top Layer"):
    """A get_layout component record, internal units (10,000 per mil)."""
    return (f"K|{designator}|{int(round(x * 10000))}|{int(round(y * 10000))}|{int(round(rotation * 1000))}|"
            f"{layer}|False|0603")


class FakeBridge:
    """Answers get_layout with the components in board, every other
    command with success; records what was asked."""

    def __init__(self, board=None):
        self.board = board or {}
        self.sent = []

    async def execute_command(self, command, params, timeout=None, **kw):
        self.sent.append((command, json.loads(json.dumps(params))))
        if command == "get_layout":
            wanted = {d.upper() for d in params["layout_designators"].split(";") if d}
            lines = ["O|0|0|1|1"]
            for d, (x, y, rot, layer) in self.board.items():
                if d.upper() in wanted:
                    lines += [f"N|{d}", k_line(d, x, y, rot, layer)]
            return {"success": True, "result": "\n".join(lines) + "\n"}
        return {"success": True, "result": {"done": command}}

    def commands(self):
        return [c for c, _ in self.sent]


def call(tool, board=None, **kw):
    bridge = FakeBridge(board)
    with mock.patch.object(main.altium_bridge, "execute_command", bridge.execute_command):
        out = asyncio.run(getattr(main, tool)(None, **kw))
    return json.loads(out), bridge


BOARD = {"R115": (1000.0, 2000.0, 90.0, "Top Layer"), "C5": (1500.0, 2000.0, 0.0, "Bottom Layer")}


class UnchangedWithoutExpectations(unittest.TestCase):
    """Without expect_*, exactly the command sent before the check existed."""

    def test_set_component_position(self):
        out, bridge = call("set_component_position", BOARD, cmp_designator="R115", x=1200, y=2000, rotation=90)
        self.assertTrue(out["success"])
        self.assertEqual(bridge.sent, [("set_component_position",
                                        {"designator": "R115", "x": 1200, "y": 2000, "rotation": 90})])

    def test_move_components(self):
        out, bridge = call("move_components", BOARD, cmp_designators=["R115", "C5"], x_offset=10, y_offset=-5)
        self.assertTrue(out["success"])
        self.assertEqual(bridge.sent, [("move_components", {"designators": ["R115", "C5"], "x_offset": 10,
                                                            "y_offset": -5, "rotation": 0})])

    def test_place_components(self):
        out, bridge = call("place_components", BOARD, placements=[
            {"designator": "R115", "x": 1200, "y": 2000, "rotation": 90},
            {"designator": "C5", "x": 1050, "y": 2000, "layer": "bottom", "locked": True}],
            board_path="C:\\b\\x.PcbDoc")
        self.assertTrue(out["success"])
        self.assertEqual(bridge.sent, [("place_components", {
            "placements": ["R115|1200.0|2000.0|90.0||||", "C5|1050.0|2000.0|-1.0|bottom|1||"],
            "board_path": "C:\\b\\x.PcbDoc"})])


class Refused(unittest.TestCase):
    """The part was moved by hand since it was read: nothing moves."""

    def assert_refused(self, out, bridge, designator):
        self.assertFalse(out["success"])
        self.assertIn("Nothing was moved", out["error"])
        self.assertEqual([c for c in bridge.commands() if c in MOVES], [])
        self.assertEqual(bridge.commands(), ["get_layout"])
        hit = next(m for m in out["mismatches"] if m["designator"] == designator)
        self.assertIsNotNone(hit["expected"])
        return hit

    def test_set_component_position_moved_by_hand(self):
        # R115 was read at 800,2000; since then it was moved by hand to 1000,2000
        out, bridge = call("set_component_position", BOARD, cmp_designator="R115", x=800, y=1900,
                           expect_x=800, expect_y=2000)
        hit = self.assert_refused(out, bridge, "R115")
        self.assertEqual(hit["on_board"], {"x": 1000.0, "y": 2000.0, "rotation": 90.0, "layer": "top"})
        self.assertEqual(hit["expected"], {"x": 800.0, "y": 2000.0})
        self.assertIn("200.0 mil away", hit["problem"])

    def test_whole_batch_is_refused_for_one_part(self):
        out, bridge = call("place_components", BOARD, placements=[
            {"designator": "R115", "x": 1200, "y": 2000, "expect_x": 1000, "expect_y": 2000},
            {"designator": "C5", "x": 1600, "y": 2000, "expect_x": 1400, "expect_y": 2000}])
        self.assert_refused(out, bridge, "C5")
        self.assertEqual([m["designator"] for m in out["mismatches"]], ["C5"])

    def test_rotation_and_side(self):
        out, bridge = call("place_components", BOARD, placements=[
            {"designator": "R115", "x": 1000, "y": 2000, "expect_x": 1000, "expect_y": 2000, "expect_rotation": 0},
            {"designator": "C5", "x": 1500, "y": 2000, "expect_layer": "top"}])
        self.assert_refused(out, bridge, "R115")
        problems = {m["designator"]: m["problem"] for m in out["mismatches"]}
        self.assertIn("rotated 90.0", problems["R115"])
        self.assertIn("bottom side", problems["C5"])

    def test_part_not_on_board(self):
        out, bridge = call("place_components", BOARD, placements=[
            {"designator": "R999", "x": 0, "y": 0, "expect_x": 5, "expect_y": 5}])
        hit = self.assert_refused(out, bridge, "R999")
        self.assertIsNone(hit["on_board"])

    def test_move_components(self):
        out, bridge = call("move_components", BOARD, cmp_designators=["R115", "C5"], x_offset=10, y_offset=0,
                           expect_positions={"R115": [1000, 2000], "C5": {"x": 1500, "y": 2010}})
        self.assert_refused(out, bridge, "C5")
        self.assertEqual([m["designator"] for m in out["mismatches"]], ["C5"])

    def test_read_failure_moves_nothing(self):
        async def failing(command, params, timeout=None, **kw):
            sent.append(command)
            return {"success": False, "error": "Altium is busy"}
        sent = []
        with mock.patch.object(main.altium_bridge, "execute_command", failing):
            out = json.loads(asyncio.run(main.set_component_position(
                None, cmp_designator="R115", x=0, y=0, expect_x=1000, expect_y=2000)))
        self.assertFalse(out["success"])
        self.assertIn("Nothing was moved", out["error"])
        self.assertEqual(sent, ["get_layout"])


class Accepted(unittest.TestCase):
    """The part is where the caller believes: read once, then moved as before."""

    def test_within_tolerance(self):
        out, bridge = call("set_component_position", BOARD, cmp_designator="r115", x=1200, y=2000,
                           expect_x=1000.3, expect_y=2000, expect_rotation=450, expect_layer="TOP")
        self.assertTrue(out["success"])
        self.assertEqual(bridge.commands(), ["get_layout", "set_component_position"])
        self.assertEqual(bridge.sent[1][1], {"designator": "r115", "x": 1200, "y": 2000, "rotation": -1})

    def test_tolerance_is_a_parameter(self):
        kw = dict(placements=[{"designator": "R115", "x": 0, "y": 0, "expect_x": 1003, "expect_y": 2000}])
        out, _ = call("place_components", BOARD, **kw)
        self.assertFalse(out["success"])
        out, bridge = call("place_components", BOARD, expect_tolerance=5, **kw)
        self.assertTrue(out["success"])
        self.assertEqual(bridge.commands(), ["get_layout", "place_components"])

    def test_place_components_sends_the_same_entries(self):
        plain = [{"designator": "R115", "x": 1200, "y": 2000}, {"designator": "C5", "x": 1, "y": 2}]
        checked = [dict(plain[0], expect_x=1000, expect_y=2000), plain[1]]
        _, before = call("place_components", BOARD, placements=plain, board_path="C:\\b\\x.PcbDoc")
        out, after = call("place_components", BOARD, placements=checked, board_path="C:\\b\\x.PcbDoc")
        self.assertTrue(out["success"])
        self.assertEqual(after.sent[1:], before.sent)
        # the positions are read on the board that is then changed, and only
        # the components that have expectations
        read = after.sent[0][1]
        self.assertEqual((read["board_path"], read["layout_designators"]), ("C:\\b\\x.PcbDoc", "R115"))
        self.assertEqual(read["layout_area"], "0|0|1|1")

    def test_move_components_only_reads_what_is_expected(self):
        out, bridge = call("move_components", BOARD, cmp_designators=["R115", "C5"], x_offset=10, y_offset=0,
                           expect_positions={"R115": {"x": 1000, "y": 2000, "layer": "top"}})
        self.assertTrue(out["success"])
        self.assertEqual(bridge.commands(), ["get_layout", "move_components"])
        self.assertEqual(bridge.sent[0][1]["layout_designators"], "R115")


class BadInput(unittest.TestCase):
    def test_refused_before_altium(self):
        cases = [
            ("set_component_position", dict(cmp_designator="R1", x=0, y=0, expect_x=5)),
            ("set_component_position", dict(cmp_designator="R1", x=0, y=0, expect_x=5, expect_y=5,
                                            expect_tolerance=-1)),
            ("set_component_position", dict(cmp_designator="R1", x=0, y=0, expect_layer="middle")),
            ("move_components", dict(cmp_designators=["R1"], x_offset=1, y_offset=1,
                                     expect_positions={"R2": [0, 0]})),
            ("move_components", dict(cmp_designators=["R1"], x_offset=1, y_offset=1,
                                     expect_positions={"R1": "here"})),
            ("place_components", dict(placements=[{"designator": "R1", "x": 0, "y": 0, "expect_y": 3}])),
            ("place_components", dict(placements=[{"designator": "R1", "x": 0, "y": 0, "expect_x": "a",
                                                   "expect_y": 3}])),
        ]
        for tool, kw in cases:
            out, bridge = call(tool, BOARD, **kw)
            self.assertFalse(out["success"], (tool, kw))
            self.assertEqual(bridge.sent, [], (tool, kw))


if __name__ == "__main__":
    unittest.main()
