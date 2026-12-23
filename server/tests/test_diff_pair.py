"""Unit tests for diff_pair (pure Python, no Altium needed).

Run from server/:  python -m unittest tests.test_diff_pair -v
"""
import asyncio
import json
import math
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import diff_pair  # noqa: E402
import main  # noqa: E402
import routing  # noqa: E402

MIL = 10000
PAD = (60 * MIL, 40 * MIL, 0)


def end(p, n, pad=PAD, exit=""):
    return {"p": (p[0] * MIL, p[1] * MIL), "n": (n[0] * MIL, n[1] * MIL), "p_pad": pad, "n_pad": pad, "exit": exit}


def mils(*points):
    return [(x * MIL, y * MIL) for x, y in points]


def distance(s, t):
    """Between two segments that do not cross."""
    def to(p, a, b):
        d = (b[0] - a[0], b[1] - a[1])
        k = max(0, min(1, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2)))
        return math.dist(p, (a[0] + k * d[0], a[1] + k * d[1]))
    a, b, c, d = s[:2], s[2:], t[:2], t[2:]
    return min(to(a, c, d), to(b, c, d), to(c, a, b), to(d, a, b))


def crosses(s, t):
    def side(a, b, p):
        v = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        return (v > 0) - (v < 0)
    a, b, c, d = s[:2], s[2:], t[:2], t[2:]
    return side(a, b, c) != side(a, b, d) and side(c, d, a) != side(c, d, b)


class PlanPairTest(unittest.TestCase):
    def check(self, plan, width, gap):
        """Every segment at 0, 45 or 90 degrees, no turn sharper than 45,
        and the lines never closer than the gap."""
        for line in (plan["p"], plan["n"]):
            for x1, y1, x2, y2 in line:
                self.assertIn(routing.angle_class(x2 - x1, y2 - y1, 0)[0], ("orthogonal", "45"))
            for a, b in zip(line, line[1:]):
                self.assertEqual(a[2:], b[:2])
                turn = diff_pair._turn(diff_pair._direction(a[:2], a[2:]), diff_pair._direction(b[:2], b[2:]))
                self.assertEqual(turn, 1, (a, b))
        for s in plan["p"]:
            for t in plan["n"]:
                self.assertFalse(crosses(s, t))
                self.assertGreaterEqual(distance(s, t), min(width + gap, plan.get("apart", math.inf)) - 1)

    def test_is_at_the_gap_at_the_pad_edge(self):
        # pads 50 mil apart, 60 long: edge at 30, pitch 5 + 7 = 12, 19 mil across for each line
        plan = diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"], [tuple(v * MIL for v in s) for s in
                                     ((0, 50, 11, 50), (11, 50, 30, 31), (30, 31, 400, 31))])
        self.assertEqual(plan["n"], [tuple(v * MIL for v in s) for s in
                                     ((0, 0, 11, 0), (11, 0, 30, 19), (30, 19, 400, 19))])
        self.assertEqual(plan["p_length"], plan["n_length"])
        self.assertEqual(plan["start_converge"], round(19 * MIL * math.sqrt(2)))
        self.check(plan, 5 * MIL, 7 * MIL)

    def test_no_room_for_the_gap_between_the_pads_turns_at_the_edge(self):
        # 6 mil between pads of 14 on a pitch of 20: at a gap of 7 a line turning on its pad comes too near the other
        plan = diff_pair.plan_pair(end((0, 20), (0, 0), (30 * MIL, 14 * MIL, 0)), mils((400, 10)), None,
                                   5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"][0], (0, 20 * MIL, 15 * MIL, 20 * MIL))
        # with the gap exactly fitting it turns on the pad
        plan = diff_pair.plan_pair(end((0, 20), (0, 0), (30 * MIL, 13 * MIL, 0)), mils((400, 10)), None,
                                   5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"][1], (11 * MIL, 20 * MIL, 15 * MIL, 16 * MIL))

    def test_pads_far_apart_turn_at_once(self):
        plan = diff_pair.plan_pair(end((0, 200), (0, 0)), mils((400, 100)), None, 5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"], [tuple(v * MIL for v in s) for s in ((0, 200, 94, 106), (94, 106, 400, 106))])
        self.check(plan, 5 * MIL, 7 * MIL)

    def test_lines_keep_the_gap_to_the_other_pad(self):
        rng = random.Random(3)
        for _ in range(500):
            w, g = rng.randint(3 * MIL, 8 * MIL), rng.randint(4 * MIL, 10 * MIL)
            wide = rng.randint(6 * MIL, 40 * MIL)
            a = wide + rng.randint(g, 5 * g)
            pad = (rng.randint(10 * MIL, 80 * MIL), wide, 0)
            plan = diff_pair.plan_pair({"p": (0, a), "n": (0, 0), "p_pad": pad, "n_pad": pad, "exit": "right"},
                                       [(900 * MIL, a // 2)], None, w, g)
            for x1, y1, x2, y2 in plan["p"]:
                # over the length of the other pad, whose near side is at wide / 2
                if min(x1, x2) < pad[0] // 2:
                    at = min(max(x1, x2), pad[0] // 2)
                    y = y1 if y1 == y2 else y1 - (at - x1)
                    self.assertGreaterEqual(y - w / 2 - wide / 2, g - 3)

    def test_rounded_waypoint_is_taken_onto_the_axis(self):
        exact = diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL)
        for off in (1, -10, 5000, -10000):
            plan = diff_pair.plan_pair(end((0, 50), (0, 0)), [(400 * MIL, 25 * MIL + off)], None, 5 * MIL, 7 * MIL)
            self.assertEqual((plan["p"], plan["n"]), (exact["p"], exact["n"]))
        # further off is meant, and routed
        plan = diff_pair.plan_pair(end((0, 50), (0, 0)), mils((300, 65), (600, 65)), None, 5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"][-1][3], 71 * MIL)

    def test_end_pads_a_little_off_the_axis_give_no_jog(self):
        for off in (1, 2107, -9999):
            stop = {"p": (600 * MIL, 50 * MIL + off), "n": (600 * MIL, off), "p_pad": PAD, "n_pad": PAD, "exit": ""}
            for way in ([], mils((300, 25))):
                plan = diff_pair.plan_pair(end((0, 50), (0, 0)), way, stop, 5 * MIL, 7 * MIL)
                self.check(plan, 5 * MIL, 7 * MIL)
                self.assertEqual((len(plan["p"]), len(plan["n"])), (5, 5))
                self.assertEqual((plan["p"][-1][2:], plan["n"][-1][2:]), (stop["p"], stop["n"]))

    def test_all_four_sides(self):
        for p, n, way in (((0, 50), (0, 0), (-400, 25)), ((0, 0), (50, 0), (25, 400)), ((0, 0), (50, 0), (25, -400))):
            plan = diff_pair.plan_pair(end(p, n), mils(way), None, 5 * MIL, 7 * MIL)
            self.check(plan, 5 * MIL, 7 * MIL)
            self.assertEqual(plan["p_length"], plan["n_length"])

    def test_pads_closer_than_the_pitch_spread_out(self):
        plan = diff_pair.plan_pair(end((0, 10), (0, 0), (30 * MIL, 6 * MIL, 0)), mils((400, 5)), None,
                                   5 * MIL, 9 * MIL)
        self.assertEqual(plan["p"][1], (15 * MIL, 10 * MIL, 17 * MIL, 12 * MIL))
        self.assertEqual(plan["n"][1], (15 * MIL, 0, 17 * MIL, -2 * MIL))

    def test_pads_at_the_pitch_go_straight(self):
        plan = diff_pair.plan_pair(end((0, 12), (0, 0), (30 * MIL, 6 * MIL, 0)), mils((400, 6)), None,
                                   5 * MIL, 7 * MIL)
        self.assertEqual((len(plan["p"]), len(plan["n"]), plan["start_converge"]), (1, 1, 0))

    def test_staggered_pads_turn_at_the_same_height(self):
        plan = diff_pair.plan_pair(end((0, 50), (8, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL)
        self.assertEqual(plan["p"][0][2], 19 * MIL)
        self.assertEqual(plan["n"][0][2], 19 * MIL)

    def test_component_at_45_degrees(self):
        plan = diff_pair.plan_pair(end((0, 40), (40, 0), (60 * MIL, 30 * MIL, 45)), mils((400, 400)), None,
                                   5 * MIL, 7 * MIL)
        self.check(plan, 5 * MIL, 7 * MIL)
        self.assertAlmostEqual(plan["p_length"], plan["n_length"], delta=3)

    def test_pad_to_pad_with_a_right_angle(self):
        # right, then up: P is on the left of the way it goes, so ends on the left
        plan = diff_pair.plan_pair(end((0, 50), (0, 0)), mils((600, 25)),
                                   end((575, 500), (625, 500), (40 * MIL, 60 * MIL, 0)), 5 * MIL, 7 * MIL)
        self.check(plan, 5 * MIL, 7 * MIL)
        self.assertEqual((plan["p"][-1][2:], plan["n"][-1][2:]), tuple(mils((575, 500), (625, 500))))
        self.assertLess(plan["p_length"], plan["n_length"])
        self.assertEqual(plan["start_converge"], plan["end_converge"])

    def test_swapped_end_pads_are_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "cross"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), [], end((600, 0), (600, 50)), 5 * MIL, 7 * MIL)

    def test_waypoint_behind_the_pads_is_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "back on itself"):
            diff_pair.plan_pair(end((0, 50), (0, 0), exit="right"), mils((-400, 25)), None, 5 * MIL, 7 * MIL)

    def test_no_room_is_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "not enough room|back on itself"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), [(400 * MIL, 26 * MIL + 5000)], None, 5 * MIL, 7 * MIL)

    def test_pads_in_line_with_the_exit_are_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "one behind the other"):
            diff_pair.plan_pair(end((0, 50), (0, 0), exit="up"), mils((0, 400)), None, 5 * MIL, 7 * MIL)

    def test_route_over_itself_is_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "crosses itself"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25), (400, 400), (200, 400), (200, -400)), None,
                                5 * MIL, 7 * MIL)

    def test_random_pairs(self):
        rng = random.Random(7)
        done = 0
        for _ in range(3000):
            w, g = rng.randint(3 * MIL, 8 * MIL), rng.randint(4 * MIL, 10 * MIL)
            a = rng.randint(20 * MIL, 60 * MIL)
            start = {"p": (rng.randint(-5, 5), a), "n": (0, 0), "p_pad": PAD, "n_pad": PAD, "exit": ""}
            way = [(rng.randint(100 * MIL, 900 * MIL), rng.randint(-600 * MIL, 600 * MIL)) for _ in range(2)]
            x, y, b = 1300 * MIL + rng.randint(0, 99), rng.randint(-600 * MIL, 600 * MIL), rng.randint(20 * MIL, 60 * MIL)
            stop = rng.choice([None, {"p": (x, y + b), "n": (x, y), "p_pad": PAD, "n_pad": PAD, "exit": ""}])
            try:
                plan = diff_pair.plan_pair(start, way, stop, w, g)
            except diff_pair.PairError:
                continue
            done += 1
            plan["apart"] = min(a, b)
            self.check(plan, w, g)
            self.assertEqual(plan["p"][0][:2], start["p"])
            if stop:
                self.assertEqual((plan["p"][-1][2:], plan["n"][-1][2:]), (stop["p"], stop["n"]))
        self.assertGreater(done, 1000)


class RouteDiffPairTest(unittest.TestCase):
    """The tool with Altium's side answered here."""

    def call(self, replies, **kwargs):
        sent = []

        async def bridge(command, params, *args, **kw):
            sent.append(params)
            return replies[params["geometry"]], None

        with mock.patch.object(main, "_bridge_json", bridge):
            return json.loads(asyncio.run(main.route_diff_pair(None, **kwargs))), sent

    @staticmethod
    def pads(rule="DiffPairs", layers=("Top Layer", "Top Layer")):
        located = [f"pad|0|{y * MIL}|{int(layer == 'Top Layer')}|{60 * MIL}|{40 * MIL}|0|{layer}|{net}"
                   for layer, net, y in ((layers[0], "D_P", 50), (layers[1], "D_N", 0))]
        return {"located": located, "layer": "Top Layer",
                "rules": [f"{5 * MIL}|{7 * MIL}|{rule}" if rule else ""] * 2}

    def test_dry_run_takes_width_and_gap_from_the_rule(self):
        reply, sent = self.call({"pair": self.pads()}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], dry_run=True)
        self.assertTrue(reply["success"], reply)
        self.assertEqual((reply["width"], reply["gap"], reply["rule"]), (5, 7, "DiffPairs"))
        self.assertEqual(reply["p"]["net"], "D_P")
        self.assertEqual(reply["p"]["tracks"][1], [11, 50, 30, 31])
        self.assertEqual([p["geometry"] for p in sent], ["pair"])

    def test_routes_both_nets_in_one_command(self):
        made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": [], "pairs_checked": 3}
        reply, sent = self.call({"pair": self.pads(), "route": made}, start=["J1-1", "J1-2"], waypoints=[[400, 25]])
        self.assertTrue(reply["success"], reply)
        self.assertEqual([p["geometry"] for p in sent], ["pair", "route"])
        tracks = sent[1]["tracks"].split("~")
        self.assertEqual([t.split("|")[5] for t in tracks], ["D_P"] * 3 + ["D_N"] * 3)
        self.assertEqual(sent[1]["width"], str(5 * MIL))

    def test_lines_under_different_rules_are_refused(self):
        answer = self.pads("DiffPair_90")
        answer["rules"][1] = f"{4 * MIL}|{8 * MIL}|DiffPair_100"
        reply, _ = self.call({"pair": answer}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], dry_run=True)
        self.assertFalse(reply["success"])
        self.assertIn("DiffPair_90", reply["error"])
        self.assertIn("DiffPair_100", reply["error"])

    def test_no_rule_needs_width_and_gap(self):
        reply, _ = self.call({"pair": self.pads(rule="")}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], dry_run=True)
        self.assertFalse(reply["success"])
        self.assertIn("width and gap", reply["error"])
        reply, _ = self.call({"pair": self.pads(rule="")}, start=["J1-1", "J1-2"], waypoints=[[400, 25]],
                             width=5, gap=7, dry_run=True)
        self.assertTrue(reply["success"], reply)

    def test_pad_on_another_layer_is_refused(self):
        reply, _ = self.call({"pair": self.pads(layers=("Top Layer", "Bottom Layer"))}, start=["J1-1", "J1-2"],
                             waypoints=[[400, 25]], dry_run=True)
        self.assertFalse(reply["success"])
        self.assertIn("Bottom Layer", reply["error"])

    def test_missing_pad(self):
        answer = self.pads()
        answer["located"][1] = ""
        reply, _ = self.call({"pair": answer}, start=["J1-1", "J1-9"], waypoints=[[400, 25]], dry_run=True)
        self.assertIn("J1-9", reply["error"])

    def test_bad_arguments(self):
        for kwargs in ({"start": ["J1-1"], "waypoints": [[1, 2]]}, {"start": ["J1-1", "J1-2"]},
                       {"start": ["J1-1", "J1-2"], "waypoints": ["J2-1"]}):
            reply, sent = self.call({}, **kwargs)
            self.assertFalse(reply["success"])
            self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
