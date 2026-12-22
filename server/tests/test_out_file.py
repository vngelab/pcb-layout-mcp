"""out_file of get_pcb_rules, query_objects, objects_in_area and get_layout
(no Altium needed: the bridge is faked).

With out_file the full result goes to the file and the reply is only a
summary; without it the reply is the full result, as before.

Run from server/:  python -m unittest tests.test_out_file -v
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import main  # noqa: E402

RULES = [{"name": "Clearance", "enabled": True, "priority": 1, "descriptor": "d", "rule_kind": "Clearance",
          "filter1": "All", "filter2": "All"},
         {"name": "Clearance_GND", "enabled": True, "priority": 2, "descriptor": "d", "rule_kind": "Clearance",
          "filter1": "InNet('GND')", "filter2": "All"},
         {"name": "Width", "enabled": False, "priority": 1, "descriptor": "d", "rule_kind": "Width",
          "filter1": "All", "filter2": ""}]
QUERY = {"success": True, "expression_run": "IsVia Or IsTrack", "engine_unit": "mil", "matched": 3,
         "by_kind": {"via": 2, "track": 1}, "board": "C:\\b\\x.PcbDoc",
         "objects": [{"kind": "via", "name": "", "net": "GND", "layer": "MultiLayer", "bounds": [0, 0, 1, 1]},
                     {"kind": "via", "name": "", "net": "GND", "layer": "MultiLayer", "bounds": [2, 2, 3, 3]}]}
AREA = {"board_path": "C:\\b\\x.PcbDoc", "origin_x": 0, "origin_y": 0, "complete": True,
        "objects": ["via|Top Layer:Bottom Layer|GND||100000|200000|240000|120000",
                    "via|Top Layer:Bottom Layer|GND||300000|200000|240000|120000",
                    "track|Top Layer|GND||0|0|1000000|0|100000"]}
LAYOUT = ("O|0|0|1000000|1000000\nN|R1\nK|R1|100000|200000|0|Top Layer|False|0603\n"
          "T|Top Layer|GND|100000|0|0|1000000|0\nB|C:\\b\\x.PcbDoc\n")


def call(tool, reply, **kw):
    sent = []

    async def fake(command, params, timeout=None, **_):
        sent.append(command)
        return {"success": True, "result": json.loads(json.dumps(reply))}
    with mock.patch.object(main.altium_bridge, "execute_command", fake):
        out = asyncio.run(getattr(main, tool)(None, **kw))
    return out, sent


class OutFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def file(self, name):
        return os.path.join(self.dir, name)

    def check(self, tool, reply, full_kw, **kw):
        """The tool's reply with out_file, the file's content, and the reply
        without out_file (which must be the same as the file's)."""
        path = self.file(tool + ".json")
        out, sent = call(tool, reply, out_file=path, **kw)
        summary = json.loads(out)
        self.assertTrue(summary["success"], summary)
        self.assertEqual(summary["out_file"], path)
        self.assertEqual(len(sent), 1)
        with open(path, encoding="utf-8") as f:
            written = json.load(f)
        plain, _ = call(tool, reply, **kw)
        self.assertEqual(written, json.loads(plain))
        self.assertLess(len(out), len(plain))
        for key in full_kw:
            self.assertNotIn(key, summary)
        return summary, written

    def test_get_pcb_rules(self):
        summary, written = self.check("get_pcb_rules", RULES, [])
        self.assertEqual(written, RULES)
        self.assertEqual((summary["rules"], summary["enabled"]), (3, 2))
        self.assertEqual(summary["by_kind"], {"Clearance": 2, "Width": 1})

    def test_get_pcb_rules_as_text(self):
        # the bridge may hand the array over as text: the file holds the array
        path = self.file("rules.json")
        summary = json.loads(call("get_pcb_rules", json.dumps(RULES), out_file=path)[0])
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), RULES)
        self.assertEqual(summary["rules"], 3)

    def test_query_objects(self):
        summary, written = self.check("query_objects", QUERY, ["objects"], expression="IsVia Or IsTrack")
        self.assertEqual(written["objects"], QUERY["objects"])
        self.assertEqual((summary["matched"], summary["listed"]), (3, 2))
        self.assertEqual(summary["by_kind"], {"via": 2, "track": 1})

    def test_objects_in_area(self):
        summary, written = self.check("objects_in_area", AREA, ["objects"], bbox=[0, 0, 200, 200])
        self.assertEqual(len(written["objects"]), 3)
        self.assertEqual((summary["total"], summary["returned"], summary["truncated"]), (3, 3, False))
        self.assertEqual(summary["by_kind"], {"via": 2, "track": 1})

    def test_get_layout_unchanged(self):
        path = self.file("layout.json")
        out, _ = call("get_layout", LAYOUT, designators=["R1"], out_file=path)
        self.assertEqual(json.loads(out), {"success": True, "out_file": path, "area": [0.0, 0.0, 100.0, 100.0],
                                           "counts": {"components": 1, "tracks": 1, "arcs": 0, "vias": 0, "fills": 0,
                                                      "regions": 0, "cutouts": 0, "pours": 0},
                                           "missing_designators": [], "board": "C:\\b\\x.PcbDoc"})
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tracks"][0]["net"], "GND")

    def test_unwritable_file(self):
        bad = os.path.join(self.dir, "no such folder", "rules.json")
        for tool, reply, kw in (("get_pcb_rules", RULES, {}), ("query_objects", QUERY, {"expression": "IsVia"}),
                                ("objects_in_area", AREA, {"bbox": [0, 0, 1, 1]})):
            out = json.loads(call(tool, reply, out_file=bad, **kw)[0])
            self.assertFalse(out["success"], tool)
            self.assertIn("Could not write", out["error"])

    def test_errors_are_not_written(self):
        async def failing(command, params, timeout=None, **_):
            return {"success": False, "error": "no board"}
        path = self.file("x.json")
        with mock.patch.object(main.altium_bridge, "execute_command", failing):
            asyncio.run(main.get_pcb_rules(None, out_file=path))
            asyncio.run(main.objects_in_area(None, bbox=[0, 0, 1, 1], out_file=path))
        self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
