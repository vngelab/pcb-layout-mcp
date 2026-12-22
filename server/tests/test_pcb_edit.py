"""Unit tests for pcb_edit (pure Python, no Altium needed).

Run from server/:  python -m unittest tests.test_pcb_edit -v
"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import main  # noqa: E402
from pcb_edit import changes, filters, move_error, moved_to, narrowed  # noqa: E402


class FiltersTest(unittest.TestCase):
    def test_encoding(self):
        f, err = filters(["Track", "via", "track"], "GND", "Top Layer", [3000, 2000, 1000, 1500])
        self.assertEqual(err, "")
        self.assertEqual(f, {"kinds": "|track|via|", "net": "GND", "layer": "Top Layer",
                             "area": "10000000|15000000|30000000|20000000", "designators": "",
                             "margin": "400000", "include_locked": "false"})
        self.assertEqual(filters(None, "", "", None)[0]["kinds"], "|track|arc|via|polygon|region|fill|")
        self.assertEqual(filters([], "", "", None)[0]["kinds"], "|track|arc|via|polygon|region|fill|")
        f = filters(["cutout"], "", "", None, ["U1", "C3"], 25, True)[0]
        self.assertEqual((f["kinds"], f["designators"], f["margin"], f["include_locked"]),
                         ("|cutout|", "U1;C3", "250000", "true"))

    def test_rejected(self):
        self.assertIn("kinds", filters(["pad"], "", "", None)[1])
        self.assertIn("area", filters(None, "", "", [0, 0, 10])[1])
        self.assertIn("no size", filters(None, "", "", [0, 0, 0, 10])[1])
        self.assertIn("net", filters(None, 'A"B', "", None)[1])
        self.assertIn("designators", filters(None, "", "", None, ["U1;U2"])[1])
        self.assertIn("100,000", filters(None, "", "", [0, 0, 200000, 10])[1])

    def test_a_delete_must_be_narrowed(self):
        self.assertFalse(narrowed(None, "", "", None))
        self.assertFalse(narrowed(["track", "arc", "via", "polygon", "region", "fill"], "", "", None))
        self.assertTrue(narrowed(["via"], "", "", None))
        self.assertTrue(narrowed(None, "GND", "", None))
        self.assertTrue(narrowed(None, "", "", [0, 0, 1, 1]))
        self.assertTrue(narrowed(None, "", "", None, ["U1"]))

    def test_case_does_not_bypass_the_guard(self):
        # #74 review: kinds in another case passed the guard and matched everything
        self.assertFalse(narrowed(["Track", "Arc", "Via", "Polygon", "Region", "Fill"], "", "", None))
        self.assertFalse(narrowed([], "", "", None))
        self.assertFalse(narrowed(["track", "arc", "via", "polygon", "region", "fill", "cutout"], "", "", None))
        self.assertTrue(narrowed(["cutout"], "", "", None))


class ChangesTest(unittest.TestCase):
    def test_encoding(self):
        c, err = changes(width_mils=7, new_net="")
        self.assertEqual(err, "")
        self.assertEqual(c, {"width": 70000, "via_size": -1, "via_hole": -1, "set_net": "true",
                             "new_net": "", "new_layer": ""})
        self.assertEqual(changes(new_layer="Bottom Layer")[0]["set_net"], "false")

    def test_rejected(self):
        self.assertIn("nothing to change", changes()[1])
        self.assertIn("positive", changes(width_mils=0)[1])
        self.assertIn("smaller", changes(via_diameter_mils=20, via_hole_mils=20)[1])


class NonCopperTest(unittest.TestCase):
    def test_needs_a_layer(self):
        # without a layer it would match the outline on every mechanical layer
        for layer in ("", "  "):
            f, err = filters(None, "", layer, [0, 0, 10, 10], non_copper=True)
            self.assertIsNone(f)
            self.assertIn("non_copper needs a layer", err)

    def test_encoding(self):
        f, err = filters(None, "", "Mechanical 13", None, non_copper=True)
        self.assertEqual(err, "")
        self.assertEqual((f["kinds"], f["layer"], f["non_copper"]), ("|track|arc|region|fill|", "Mechanical 13", "true"))
        self.assertEqual(filters(["Track"], "", "Keep-Out Layer", None, non_copper=True)[0]["kinds"], "|track|")
        # without the flag the request is what it was
        self.assertNotIn("non_copper", filters(None, "", "Top Layer", None)[0])

    def test_kinds_are_drawing_only(self):
        for kind in ("via", "polygon", "cutout"):
            self.assertIn("with non_copper", filters([kind], "", "Keep-Out Layer", None, non_copper=True)[1])

    def test_no_net_change(self):
        for net in ("", "GND"):
            c, err = changes(new_net=net, non_copper=True)
            self.assertIsNone(c)
            self.assertIn("no net", err)
        self.assertEqual(changes(new_layer="Mechanical 1", non_copper=True)[1], "")


class MoveTest(unittest.TestCase):
    def test_encoding(self):
        c, err = changes(move_mils=[12.5, -3])
        self.assertEqual(err, "")
        self.assertEqual((c["move"], c["move_x"], c["move_y"]), ("true", 125000, -30000))
        # a move alone is a change; without one no move field is sent
        self.assertNotIn("move", changes(width_mils=7)[0])

    def test_two_numbers(self):
        for bad in ([10], [1, 2, 3], "10,10", [10, "5"], [True, 0], {"dx": 1, "dy": 1}):
            c, err = changes(move_mils=bad)
            self.assertIsNone(c, bad)
            self.assertIn("[dx, dy]", err)
        self.assertIn("moves nothing", changes(move_mils=[0, 0])[1])
        self.assertIn("100,000", changes(move_mils=[200000, 0])[1])

    def test_pours_are_not_moved(self):
        self.assertIn("pour", move_error(["track", "polygon"], [10, 0]))
        self.assertIn("cutout", move_error(["cutout"], [10, 0]))
        self.assertEqual(move_error(None, [10, 0]), "")
        self.assertEqual(move_error(["track", "via"], [10, 0]), "")
        self.assertEqual(move_error(["polygon"], None), "")

    def test_moved_to(self):
        self.assertEqual(moved_to({"kind": "track", "x1": 0, "y1": 0, "x2": 100, "y2": 0, "width_mils": 10},
                                  [5, -10]), {"x1": 5, "y1": -10, "x2": 105, "y2": -10})
        self.assertEqual(moved_to({"kind": "via", "x": 1, "y": 2, "diameter_mils": 20}, [1, 1]), {"x": 2, "y": 3})
        self.assertEqual(moved_to({"kind": "fill", "left": 0, "bottom": 0, "right": 10, "top": 10}, [1, 0]),
                         {"left": 1, "bottom": 0, "right": 11, "top": 10})
        self.assertIsNone(moved_to({"kind": "polygon", "left": 0}, [1, 0]))


class FakeEditBridge:
    """Answers edit_pcb_objects with the objects given; records the requests."""

    def __init__(self, objects=(), **extra):
        self.result = {"success": True, "matched": len(objects), "objects": list(objects), **extra}
        self.sent = []

    async def execute_command(self, command, params, timeout=None, **kw):
        self.sent.append((command, json.loads(json.dumps(params))))
        return {"success": True, "result": json.loads(json.dumps(self.result))}


def call(tool, bridge, **kw):
    with mock.patch.object(main.altium_bridge, "execute_command", bridge.execute_command):
        return json.loads(asyncio.run(getattr(main, tool)(None, **kw)))


class ToolsTest(unittest.TestCase):
    def test_non_copper_without_layer_goes_nowhere(self):
        for tool, kw in (("delete_pcb_objects", {}), ("modify_pcb_objects", {"move_mils": [10, 0]})):
            bridge = FakeEditBridge()
            out = call(tool, bridge, non_copper=True, area=[0, 0, 100, 100], **kw)
            self.assertFalse(out["success"], tool)
            self.assertIn("needs a layer", out["error"])
            self.assertEqual(bridge.sent, [])

    def test_fields_reach_altium(self):
        bridge = FakeEditBridge()
        call("delete_pcb_objects", bridge, non_copper=True, layer="Keep-Out Layer", dry_run=True)
        command, params = bridge.sent[0]
        self.assertEqual(command, "edit_pcb_objects")
        self.assertEqual((params["action"], params["non_copper"], params["layer"], params["dry_run"]),
                         ("delete", "true", "Keep-Out Layer", "true"))

        bridge = FakeEditBridge()
        call("modify_pcb_objects", bridge, non_copper=True, layer="Mechanical 13", new_layer="Mechanical 1",
             move_mils=[0, -50])
        params = bridge.sent[0][1]
        self.assertEqual((params["action"], params["non_copper"], params["new_layer"], params["move"],
                          params["move_x"], params["move_y"], params["set_net"]),
                         ("modify", "true", "Mechanical 1", "true", 0, -500000, "false"))

    def test_without_flags_the_request_is_unchanged(self):
        bridge = FakeEditBridge()
        call("modify_pcb_objects", bridge, net="GND", width_mils=10)
        params = bridge.sent[0][1]
        for key in ("non_copper", "move", "move_x", "move_y"):
            self.assertNotIn(key, params)

    def test_refused_before_altium(self):
        for kw, text in (({"new_net": "GND"}, "no net"), ({"move_mils": [5]}, "[dx, dy]")):
            bridge = FakeEditBridge()
            out = call("modify_pcb_objects", bridge, non_copper=True, layer="Keep-Out Layer", **kw)
            self.assertIn(text, out["error"])
            self.assertEqual(bridge.sent, [])
        bridge = FakeEditBridge()
        out = call("modify_pcb_objects", bridge, kinds=["polygon"], net="GND", move_mils=[5, 0])
        self.assertIn("pour", out["error"])
        self.assertEqual(bridge.sent, [])

    def test_dry_run_shows_where_objects_go(self):
        bridge = FakeEditBridge(
            [{"kind": "track", "net": "", "layer": "Keep-Out Layer", "keepout": True,
              "x1": 0, "y1": 0, "x2": 100, "y2": 0, "width_mils": 10},
             {"kind": "region", "net": "", "layer": "Keep-Out Layer", "keepout": True,
              "left": 0, "bottom": 0, "right": 50, "top": 50}],
            dry_run=True, changed=0, unchanged=0, polygons_not_moved=0)
        out = call("modify_pcb_objects", bridge, non_copper=True, layer="Keep-Out Layer", area=[-10, -10, 200, 200],
                   move_mils=[20, 30], dry_run=True)
        self.assertEqual(bridge.sent[0][1]["dry_run"], "true")
        self.assertEqual(out["move_mils"], [20, 30])
        self.assertEqual(out["objects"][0]["moved_to"], {"x1": 20, "y1": 30, "x2": 120, "y2": 30})
        self.assertEqual(out["objects"][1]["moved_to"], {"left": 20, "bottom": 30, "right": 70, "top": 80})
        self.assertNotIn("polygons_note", out)

    def test_pours_matched_by_default_are_reported(self):
        bridge = FakeEditBridge([{"kind": "polygon", "net": "GND", "layer": "Top Layer", "left": 0, "bottom": 0,
                                  "right": 10, "top": 10, "name": "P1"}], polygons_not_moved=1)
        out = call("modify_pcb_objects", bridge, net="GND", move_mils=[5, 0], dry_run=True)
        self.assertNotIn("moved_to", out["objects"][0])
        self.assertIn("not moved", out["polygons_note"])


if __name__ == "__main__":
    unittest.main()
