"""dry_run of place_components and place_copper (no Altium needed: the
bridge is faked).

A dry run must send nothing to Altium that changes the board: place_components
only reads where the components are; place_copper does not go to Altium.

Run from server/:  python -m unittest tests.test_dry_run -v
"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import main  # noqa: E402
import pcb_layout  # noqa: E402
from tests.test_placement_expect import FakeBridge  # noqa: E402

BOARD = {"R115": (1000.0, 2000.0, 90.0, "Top Layer"), "C5": (1500.0, 2000.0, 0.0, "Bottom Layer")}


def call(tool, board=None, **kw):
    bridge = FakeBridge(board)
    with mock.patch.object(main.altium_bridge, "execute_command", bridge.execute_command):
        out = asyncio.run(getattr(main, tool)(None, **kw))
    return json.loads(out), bridge


class PlaceComponentsDryRun(unittest.TestCase):
    def test_from_and_to(self):
        out, bridge = call("place_components", BOARD, dry_run=True, board_path="C:\\b\\x.PcbDoc", placements=[
            {"designator": "R115", "x": 1200, "y": 2000},
            {"designator": "C5", "x": 1600, "y": 1900, "rotation": 180, "layer": "top", "locked": True,
             "designator_text": {"x": 1600, "y": 1950, "rotation": 0, "height": 40, "stroke_width": 5}},
            {"designator": "R999", "x": 0, "y": 0}])
        self.assertTrue(out["success"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(bridge.commands(), ["get_layout"])
        self.assertEqual(bridge.sent[0][1]["board_path"], "C:\\b\\x.PcbDoc")
        self.assertEqual(bridge.sent[0][1]["layout_designators"], "R115;C5;R999")
        moves = {m["designator"]: m for m in out["moves"]}
        self.assertEqual(moves["R115"]["from"], {"x": 1000.0, "y": 2000.0, "rotation": 90.0, "layer": "top"})
        # no rotation or layer given: both kept
        self.assertEqual(moves["R115"]["to"], {"x": 1200.0, "y": 2000.0, "rotation": 90.0, "layer": "top"})
        self.assertEqual(moves["C5"]["to"], {"x": 1600.0, "y": 1900.0, "rotation": 180.0, "layer": "top",
                                             "locked": True})
        self.assertEqual(moves["C5"]["texts_placed"], ["designator_text"])
        self.assertEqual(out["missing_designators"], ["R999"])
        self.assertEqual(out["would_place"], 2)

    def test_expectations_still_refuse(self):
        out, bridge = call("place_components", BOARD, dry_run=True, placements=[
            {"designator": "R115", "x": 1200, "y": 2000, "expect_x": 800, "expect_y": 2000}])
        self.assertFalse(out["success"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["mismatches"][0]["designator"], "R115")
        self.assertEqual(bridge.commands(), ["get_layout"])

    def test_bad_input_is_refused_first(self):
        out, bridge = call("place_components", BOARD, dry_run=True, placements=[{"designator": "R1", "x": 0}])
        self.assertFalse(out["success"])
        self.assertEqual(bridge.sent, [])

    def test_read_failure(self):
        async def failing(command, params, timeout=None, **kw):
            sent.append(command)
            return {"success": False, "error": "no board"}
        sent = []
        with mock.patch.object(main.altium_bridge, "execute_command", failing):
            out = json.loads(asyncio.run(main.place_components(
                None, placements=[{"designator": "R1", "x": 0, "y": 0}], dry_run=True)))
        self.assertFalse(out["success"])
        self.assertEqual(sent, ["get_layout"])


COPPER = {
    "tracks": [{"net": "GND", "layer": "Top Layer", "width": 10.0, "start": [0.0, 0.0], "end": [100.0, 0.0]}],
    "arcs": [{"net": "GND", "layer": "Top Layer", "width": 8.0, "center": [50.0, 50.0], "radius": 25.0,
              "start_angle": 0.0, "end_angle": 90.0}],
    "vias": [{"net": "GND", "x": 50.0, "y": 50.0, "diameter": 24.0, "hole": 12.0, "start_layer": "Top Layer",
              "end_layer": "Bottom Layer"}],
    "fills": [{"net": "", "layer": "Bottom Layer", "corner1": [0.0, 0.0], "corner2": [20.0, 10.0],
               "rotation": 0.0}],
    "regions": [{"net": "VCC", "layer": "Top Layer",
                 "outline": [{"x": 0.0, "y": 0.0}, {"x": 10.0, "y": 0.0}, {"x": 10.0, "y": 10.0}]}],
    "cutouts": [{"layer": "Multi Layer", "outline": [{"x": 0.0, "y": 0.0}, {"x": 5.0, "y": 0.0},
                                                    {"x": 5.0, "y": 5.0}]}],
    "pours": [{"name": "GND_TOP", "net": "GND", "layer": "Top Layer", "hatch": "solid", "pour_over": "same_net",
               "remove_dead_copper": True, "remove_islands": True, "island_area_sq_mils": 2500.0,
               "remove_necks": False, "neck_width_mils": 5.0, "grid": 0.0, "track_width": 0.0,
               "arc_approximation": 0.0, "pour_index": 0, "locked": False, "obey_cutouts": True,
               "optimal_void_rotation": False,
               "outline": [{"x": 0.0, "y": 0.0}, {"x": 100.0, "y": 0.0},
                           {"x": 100.0, "y": 100.0, "arc": {"center": [50.0, 100.0], "radius": 50.0,
                                                            "start_angle": 0.0, "end_angle": 180.0}},
                           {"x": 0.0, "y": 100.0}]}],
}


class PlaceCopperDryRun(unittest.TestCase):
    def test_nothing_goes_to_altium(self):
        out, bridge = call("place_copper", dry_run=True, board_path="C:\\b\\x.PcbDoc", **COPPER)
        self.assertTrue(out["success"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(bridge.sent, [])
        self.assertIn("not_checked", out)
        # what it lists is what would be added: the copper as given
        self.assertEqual(out["would_add"], COPPER)
        self.assertEqual(out["counts"], {k: 1 for k in COPPER})

    def test_listing_is_what_altium_would_be_given(self):
        # encoding the listed copper again gives the very spec a real call sends
        no_fills = {k: v for k, v in COPPER.items() if k != "fills"}
        for copper, transform in ((COPPER, {"dx": 10, "dy": -5}),
                                  (no_fills, {"dx": 10, "dy": -5, "rotation": 30, "about": [5, 5], "mirror": True})):
            lines = pcb_layout.encode_copper(copper, transform, {"GND": "GND2"})
            self.assertEqual(pcb_layout.encode_copper(pcb_layout.describe_copper(lines)), lines)

    def test_transform_and_rename(self):
        out, _ = call("place_copper", dry_run=True, tracks=COPPER["tracks"], vias=COPPER["vias"],
                      transform={"dx": 10, "dy": -5}, rename_nets={"GND": "GND2"})
        self.assertEqual(out["would_add"]["tracks"][0]["start"], [10.0, -5.0])
        self.assertEqual(out["would_add"]["tracks"][0]["net"], "GND2")
        self.assertEqual((out["would_add"]["vias"][0]["x"], out["would_add"]["vias"][0]["net"]), (60.0, "GND2"))

    def test_same_checks_as_a_real_call(self):
        for kw in (dict(tracks=[{"net": "GND", "layer": "Top Layer"}]), dict(),
                   dict(fills=COPPER["fills"], transform={"rotation": 90}),
                   dict(tracks=[dict(COPPER["tracks"][0], width="wide")])):
            real, real_bridge = call("place_copper", **kw)
            dry, dry_bridge = call("place_copper", dry_run=True, **kw)
            self.assertFalse(real["success"], kw)
            self.assertEqual(dry, real, kw)
            self.assertEqual((real_bridge.sent, dry_bridge.sent), ([], []))

    def test_non_copper_dry_run_shows_the_keepout_line(self):
        keepout = [{"net": "", "layer": "Keep-Out Layer", "width": 5.0, "start": [0.0, 0.0], "end": [100.0, 0.0]}]
        out, bridge = call("place_copper", dry_run=True, non_copper=True, tracks=keepout)
        self.assertTrue(out["success"])
        self.assertTrue(out["non_copper"])
        self.assertEqual(out["would_add"]["tracks"], keepout)
        self.assertEqual(bridge.sent, [])
        # without the flag the dry run lists it all the same (Altium refuses the layer) and says nothing of it
        out, _ = call("place_copper", dry_run=True, tracks=keepout)
        self.assertEqual(out["would_add"]["tracks"], keepout)
        self.assertNotIn("non_copper", out)

    def test_non_copper_goes_with_the_command(self):
        keepout = [{"net": "", "layer": "Mechanical 13", "width": 5.0, "start": [0.0, 0.0], "end": [100.0, 0.0]}]
        sent = []

        async def fake(command, params, timeout=None, **_):
            with open(params["copper_spec_file"], encoding="utf-8-sig") as f:
                sent.append((command, dict(params), f.read().splitlines()))
            return {"success": True, "result": {"success": True, "tracks": 1}}
        with mock.patch.object(main.altium_bridge, "execute_command", fake):
            asyncio.run(main.place_copper(None, tracks=keepout, non_copper=True))
            asyncio.run(main.place_copper(None, tracks=keepout))
        # the same spec both times; only the flag differs
        self.assertEqual(sent[0][2], pcb_layout.encode_copper({"tracks": keepout}))
        self.assertEqual(sent[1][2], sent[0][2])
        self.assertEqual(sent[0][1]["non_copper"], "true")
        self.assertNotIn("non_copper", sent[1][1])

    def test_real_call_unchanged(self):
        sent = []

        async def fake(command, params, timeout=None, **_):
            with open(params["copper_spec_file"], encoding="utf-8-sig") as f:
                sent.append((command, f.read().splitlines()))
            return {"success": True, "result": {"success": True, "tracks": 1}}
        with mock.patch.object(main.altium_bridge, "execute_command", fake):
            out = json.loads(asyncio.run(main.place_copper(None, tracks=COPPER["tracks"])))
        self.assertTrue(out["success"])
        self.assertEqual(sent, [("place_copper", pcb_layout.encode_copper({"tracks": COPPER["tracks"]}))])


if __name__ == "__main__":
    unittest.main()
