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


def arc_points(arc, step=3):
    """Points on an arc, from its start angle counter-clockwise to its end angle."""
    sweep = (arc["end_angle"] - arc["start_angle"]) % 360
    n = max(1, math.ceil(sweep / step))
    angles = [math.radians(arc["start_angle"] + sweep * i / n) for i in range(n + 1)]
    return [(arc["center"][0] + arc["radius"] * math.cos(a), arc["center"][1] + arc["radius"] * math.sin(a))
            for a in angles]


def to_piece(p, piece):
    """From a point to a piece of a line."""
    if piece["kind"] == "track":
        return distance(piece["from"] + piece["to"], (*p, p[0] + 1e-3, p[1]))
    dx, dy = p[0] - piece["center"][0], p[1] - piece["center"][1]
    sweep = (piece["end_angle"] - piece["start_angle"]) % 360
    if (math.degrees(math.atan2(dy, dx)) - piece["start_angle"]) % 360 <= sweep:
        return abs(math.hypot(dx, dy) - piece["radius"])
    ends = arc_points(piece)
    return min(math.dist(p, ends[0]), math.dist(p, ends[-1]))


def closest(a, b):
    """The least distance between two lines given as pieces."""
    def points(piece):
        return arc_points(piece, 7.5) if piece["kind"] == "arc" else [piece["from"], piece["to"]]
    return min(to_piece(p, t) for one, other in ((a, b), (b, a)) for s in one for p in points(s) for t in other)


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


class RoundedPairTest(unittest.TestCase):
    """corner_radius: every corner an arc."""

    def check(self, plan, start, stop=None):
        """Each line runs without a break from pad to pad, every track is at
        0, 45 or 90 degrees, and the line turns only in arcs, but for 45 degree
        corners next to a track too short for an arc of half the width."""
        for name in "pn":
            pieces = plan[f"{name}_pieces"]
            self.assertEqual(plan[name], [s["from"] + s["to"] for s in pieces if s["kind"] == "track"])
            self.assertEqual(pieces[0]["from"], start[name])
            if stop:
                self.assertEqual(pieces[-1]["to"], stop[name])
            length = 0
            heading = None
            for before, piece in zip([None] + pieces, pieces):
                if before:
                    self.assertEqual(before["to"], piece["from"])
                if piece["kind"] == "track":
                    dx, dy = (piece["to"][i] - piece["from"][i] for i in (0, 1))
                    self.assertIn(routing.angle_class(dx, dy, 0)[0], ("orthogonal", "45"))
                    length += math.hypot(dx, dy)
                    enters = leaves = math.degrees(math.atan2(dy, dx)) % 360
                else:
                    ends = arc_points(piece)[::len(arc_points(piece)) - 1]
                    a1, a2 = piece["start_angle"], piece["end_angle"]
                    length += piece["radius"] * math.radians((a2 - a1) % 360)
                    enters, leaves = (a1 + 90) % 360, (a2 + 90) % 360
                    if math.dist(ends[0], piece["from"]) > math.dist(ends[1], piece["from"]):
                        ends.reverse()
                        enters, leaves = (a2 - 90) % 360, (a1 - 90) % 360
                    for made, wanted in zip(ends, (piece["from"], piece["to"])):
                        for i in (0, 1):
                            self.assertAlmostEqual(made[i], wanted[i], delta=2.001)
                if heading is not None and round(heading - enters) % 360:
                    self.assertIn(round(heading - enters) % 360, (45, 315))
                    short = min(math.dist(s["from"], s["to"]) for s in (before, piece) if s["kind"] == "track")
                    self.assertLess(short, piece["width"] * math.tan(math.pi / 8) + 3)
                heading = leaves
            self.assertAlmostEqual(plan[f"{name}_length"], length, delta=1)

    def arcs(self, plan, name):
        return [s for s in plan[f"{name}_pieces"] if s["kind"] == "arc"]

    def test_gap_is_the_same_all_along_the_corner(self):
        for radius, way in ((40, ((300, 25), (300, 500))), (40, ((300, 25), (300, -500))), (17, ((300, 25), (300, 500))),
                            (60, ((300, 25), (500, 225))), (60, ((300, 25), (500, -175))),
                            (100, ((300, 25), (500, 225), (300, 425)))):
            start = end((0, 50), (0, 0))
            plan = diff_pair.plan_pair(start, mils(*way), None, 5 * MIL, 7 * MIL, 0, radius * MIL)
            self.check(plan, start)
            pairs = [(p, n) for p in self.arcs(plan, "p") for n in self.arcs(plan, "n") if p["center"] == n["center"]]
            self.assertEqual(len(pairs), len(way) - 1)
            for p, n in pairs:
                self.assertEqual(sorted((p["radius"], n["radius"])), [(radius - 6) * MIL, (radius + 6) * MIL])
                self.assertEqual((p["start_angle"], p["end_angle"]), (n["start_angle"], n["end_angle"]))
                for a, b in ((p, plan["n_pieces"]), (n, plan["p_pieces"])):
                    for point in arc_points(a, 1):
                        self.assertAlmostEqual(min(to_piece(point, s) for s in b), 12 * MIL, delta=2)

    def test_right_angle_is_one_arc(self):
        start = end((0, 12), (0, 0), (30 * MIL, 6 * MIL, 0))
        plan = diff_pair.plan_pair(start, mils((300, 6), (300, 400)), None, 5 * MIL, 7 * MIL, 0, 50 * MIL)
        # left turn about (250, 56): P is the inner line
        self.assertEqual([s["kind"] for s in plan["p_pieces"]], ["track", "arc", "track"])
        self.assertEqual(plan["p_pieces"][1], {
            "kind": "arc", "width": 5 * MIL, "from": (250 * MIL, 12 * MIL), "to": (294 * MIL, 56 * MIL),
            "center": (250 * MIL, 56 * MIL), "radius": 44 * MIL, "start_angle": 270, "end_angle": 0})
        self.assertEqual(plan["n_pieces"][1]["radius"], 56 * MIL)
        self.assertEqual(plan["p_length"], round((250 + 344 + 44 * math.pi / 2) * MIL))
        # the other way P is outside, and its arc still counter-clockwise from start to end
        plan = diff_pair.plan_pair(start, mils((300, 6), (300, -400)), None, 5 * MIL, 7 * MIL, 0, 50 * MIL)
        arc = plan["p_pieces"][1]
        self.assertEqual((arc["center"], arc["radius"]), ((250 * MIL, -44 * MIL), 56 * MIL))
        self.assertEqual((arc["start_angle"], arc["end_angle"]), (0, 90))
        self.assertEqual((arc["from"], arc["to"]), ((250 * MIL, 12 * MIL), (306 * MIL, -44 * MIL)))

    def test_corners_at_the_pads_are_round_and_keep_the_gap(self):
        # room for the gap between the pads; none, pads apart; none, pads closer than the pair
        for apart, pad in ((50, PAD), (20, (30 * MIL, 14 * MIL, 0)), (10, (30 * MIL, 6 * MIL, 0))):
            start = end((0, apart), (0, 0), pad)
            stop = end((900, apart), (900, 0), pad)
            for way in ((), ((300, apart / 2), (450, apart / 2 + 150), (600, apart / 2))):
                plan = diff_pair.plan_pair(start, mils(*way), stop, 5 * MIL, 7 * MIL, 0, 25 * MIL)
                self.check(plan, start, stop)
                self.assertGreaterEqual(closest(plan["p_pieces"], plan["n_pieces"]), min(apart, 12) * MIL - 2)
                for name in "pn":
                    own = [a["radius"] for a in self.arcs(plan, name) if a["radius"] not in (19 * MIL, 31 * MIL)]
                    self.assertEqual(len(own), 4 if apart != 10 else 0)
                    self.assertLessEqual(max(own, default=0), 25 * MIL)

    def test_line_is_straight_to_the_edge_of_pads_without_room_between_them(self):
        start = end((0, 20), (0, 0), (30 * MIL, 14 * MIL, 0))
        plan = diff_pair.plan_pair(start, mils((400, 10)), None, 5 * MIL, 7 * MIL, 0, 25 * MIL)
        for name in "pn":
            self.assertGreaterEqual(plan[f"{name}_pieces"][0]["to"][0], 15 * MIL - 1)
            self.assertEqual(plan[f"{name}_pieces"][1]["kind"], "arc")

    def test_random_pairs(self):
        rng = random.Random(7)
        done = 0
        for _ in range(1200):
            w, g = rng.randint(3 * MIL, 8 * MIL), rng.randint(4 * MIL, 10 * MIL)
            a = rng.randint(20 * MIL, 60 * MIL)
            start = {"p": (rng.randint(-5, 5), a), "n": (0, 0), "p_pad": PAD, "n_pad": PAD, "exit": ""}
            way = [(rng.randint(100 * MIL, 900 * MIL), rng.randint(-600 * MIL, 600 * MIL)) for _ in range(2)]
            x, y, b = 1300 * MIL + rng.randint(0, 99), rng.randint(-600 * MIL, 600 * MIL), rng.randint(20 * MIL, 60 * MIL)
            stop = rng.choice([None, {"p": (x, y + b), "n": (x, y), "p_pad": PAD, "n_pad": PAD, "exit": ""}])
            radius = rng.randint(w + g, 60 * MIL)
            try:
                plan = diff_pair.plan_pair(start, way, stop, w, g, 0, radius)
            except diff_pair.PairError:
                continue
            done += 1
            self.check(plan, start, stop)
            self.assertGreaterEqual(closest(plan["p_pieces"], plan["n_pieces"]), min(w + g, a, b) - 2)
        self.assertGreater(done, 400)

    def test_two_corners_with_nothing_between_them(self):
        start = end((0, 12), (0, 0), (30 * MIL, 6 * MIL, 0))
        plan = diff_pair.plan_pair(start, mils((300, 6), (300, 106), (50, 106)), None, 5 * MIL, 7 * MIL, 0, 50 * MIL)
        self.check(plan, start)
        self.assertEqual([s["kind"] for s in plan["p_pieces"]], ["track", "arc", "arc", "track"])

    def test_no_room_for_the_radius_is_refused(self):
        way = mils((300, 25), (300, 100), (600, 100))
        diff_pair.plan_pair(end((0, 50), (0, 0)), way, None, 5 * MIL, 7 * MIL, 0, 37 * MIL)
        with self.assertRaisesRegex(diff_pair.PairError, r"not enough room .* near 300, 25 mil.*corner_radius"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), way, None, 5 * MIL, 7 * MIL, 0, 38 * MIL)

    def test_radius_too_small_for_the_pair_is_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "at least 8.5 mil"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL, 0, 84999)
        diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL, 0, 85000)

    def test_radius_and_chamfer_together_are_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "not both"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25)), None, 5 * MIL, 7 * MIL, 20 * MIL, 20 * MIL)

    def test_route_over_itself_is_refused(self):
        with self.assertRaisesRegex(diff_pair.PairError, "crosses itself"):
            diff_pair.plan_pair(end((0, 50), (0, 0)), mils((400, 25), (400, 400), (200, 400), (200, -400)), None,
                                5 * MIL, 7 * MIL, 0, 40 * MIL)


class MatchLengthsTest(unittest.TestCase):
    """match: loops on the shorter line until both are the same length."""

    W, G = 5 * MIL, 7 * MIL

    @staticmethod
    def length(pieces):
        return sum(piece["radius"] * math.radians((piece["end_angle"] - piece["start_angle"]) % 360)
                   if piece["kind"] == "arc" else math.dist(piece["from"], piece["to"]) for piece in pieces)

    @staticmethod
    def points(pieces, step):
        """(x, y, length up to there) along a line, step apart or closer."""
        found, before = [], 0
        for piece in pieces:
            if piece["kind"] == "track":
                size = math.dist(piece["from"], piece["to"])
                n = max(1, math.ceil(size / step))
                on = [tuple(a + (b - a) * i / n for a, b in zip(piece["from"], piece["to"])) for i in range(n + 1)]
            else:
                on = arc_points(piece, 5)
                size = piece["radius"] * math.radians((piece["end_angle"] - piece["start_angle"]) % 360)
                if math.dist(on[0], piece["from"]) > math.dist(on[-1], piece["from"]):
                    on.reverse()
            found += [(x, y, before + size * i / (len(on) - 1)) for i, (x, y) in enumerate(on)]
            before += size
        return found

    def heights(self, line, old, w):
        """How far each loop of a line gets from the line without them."""
        found, inside = [], False
        for x, y, _ in self.points(line, w / 2):
            off = min(to_piece((x, y), s) for s in old)
            if off > w / 4:
                found = found[:-1] + [max(found[-1], off)] if inside else found + [off]
            inside = off > w / 4
        return found

    def matched(self, start, way, stop=None, w=W, g=G, radius=0, spacing=True, outward=True, **match):
        """The plan with matched lengths, checked against the one without.
        outward: the pair does not come back next to its loops."""
        plain = diff_pair.plan_pair(start, way, stop, w, g, 0, radius)
        plan = diff_pair.plan_pair(start, way, stop, w, g, 0, radius, match)
        tuning = plan["tuning"]
        name, other = ("p", "n") if tuning["line"] == "p" else ("n", "p")
        self.assertEqual(tuning["difference_before"], plain["p_length"] - plain["n_length"])
        self.assertEqual(plan[f"{other}_pieces"], plain[f"{other}_pieces"])
        if not tuning["loops"]:
            self.assertEqual(plan[f"{name}_pieces"], plain[f"{name}_pieces"])
            return plan
        line, beside, old = plan[f"{name}_pieces"], plan[f"{other}_pieces"], plain[f"{name}_pieces"]
        # Within nine tenths of the tolerance, and no further than one loop takes it
        left = self.length(beside) - self.length(line)
        self.assertGreaterEqual(left, -1000)
        self.assertLessEqual(left, 0.9 * match.get("tolerance", 0) + 1000)
        self.assertEqual(plan[name], [s["from"] + s["to"] for s in line if s["kind"] == "track"])
        self.assertAlmostEqual(plan[f"{name}_length"], self.length(line), delta=1)
        self.assertAlmostEqual(tuning["added"], self.length(line) - self.length(old), delta=1)
        self.assertEqual((line[0]["from"], line[-1]["to"]), (old[0]["from"], old[-1]["to"]))
        for before, piece in zip(line, line[1:]):
            self.assertEqual(before["to"], piece["from"])
        for piece in line:
            if piece["kind"] == "track":
                self.assertIsNotNone(diff_pair._direction(piece["from"], piece["to"]))
        self.assertGreaterEqual(closest(line, beside), min(w + g, closest(old, beside)) - 2)
        if not match.get("height"):
            self.assertFalse(tuning["short_sides"])
            for high in self.heights(line, old, w):
                self.assertGreaterEqual(high * math.sqrt(2), w)
                # The lines are at most 3 times their gap apart
                self.assertLessEqual(high, 2 * g + 100)
        points = self.points(line, w)
        added = [min(to_piece(p[:2], s) for s in old) for p in points]
        # Seen from the other line every loop is behind the line it is on
        if outward:
            self.assertAlmostEqual(max(added), tuning["height"], delta=100)
        for p, off in zip(points, added):
            if outward and off > w / 2:
                self.assertGreaterEqual(min(to_piece(p[:2], s) for s in beside), w + g + off - 3)
        if spacing:
            # What a loop comes between is 4 widths of copper apart, 5 from centre to centre, and
            # 2 from centre to centre in a row of loops
            nearest = [min(range(len(old)), key=lambda k: to_piece(p[:2], old[k])) for p in points]
            for i, a in enumerate(points):
                for j, b in enumerate(points[i + 1:], i + 1):
                    apart = math.dist(a[:2], b[:2])
                    if max(added[i], added[j]) > w / 4 and b[2] - a[2] > 1.35 * apart + w:
                        self.assertGreaterEqual(apart, (2 if nearest[i] == nearest[j] else 5) * w - 5, (a, b))
        return plan

    @staticmethod
    def staggered(by):
        """Pads 50 mil apart whose P line starts by mil further back."""
        return end((-by, 50), (0, 0), exit="right")

    def test_example(self):
        # 18.75 mil on a line of 6.3167 mil with a gap of 5 mil
        for height, loops, high in ((75000, 3, 75440), (50000, 5, 45270), (0, 5, 45270)):
            plan = self.matched(self.staggered(18.75), mils((800, 25)), w=63167, g=50000, height=height)
            tuning = plan["tuning"]
            self.assertEqual((tuning["difference_before"], tuning["line"], tuning["loops"]), (187500, "n", loops))
            self.assertAlmostEqual(tuning["height"], high, delta=10)
            self.assertFalse(tuning["short_sides"])
            self.assertAlmostEqual(tuning["gaps"], (high + 50000) / 50000, delta=0.001)

    def test_by_default_the_lines_stay_within_twice_their_gap(self):
        for w, g in ((5, 7), (6.3167, 5), (4, 8), (6, 4.5)):
            w, g = round(w * MIL), round(g * MIL)
            for radius in (0, 20 * MIL, 60 * MIL):
                for by in (17, 20, 27):
                    tuning = self.matched(self.staggered(by), mils((1200, 25)), w=w, g=g, radius=radius)["tuning"]
                    self.assertEqual(tuning["gap"], round(tuning["height"] + g))
                    # One more loop would make the sides shorter than 1.5 widths, one less the gap too wide
                    more, less = (diff_pair._loop_adding(abs(tuning["difference_before"]) / n, w, radius).height
                                  if n else math.inf for n in (tuning["loops"] + 1, tuning["loops"] - 1))
                    # Over twice the gap only where the next lower loops have sides shorter than the width
                    self.assertTrue(tuning["gaps"] < 2.001 or more * math.sqrt(2) < w, (w, g, radius, by))
                    self.assertLess(tuning["gaps"], 2.2)
                    self.assertTrue(more * math.sqrt(2) < 1.5 * w or more < tuning["height"] and less > g)

    def test_the_top_of_a_loop_is_three_widths_long(self):
        plan = self.matched(self.staggered(20), mils((900, 25)))
        base = max(plan["n"], key=lambda t: abs(t[2] - t[0]))[1]
        level = [(y1 < base - self.W / 2, x2 - x1) for x1, y1, x2, y2 in plan["n"] if y1 == y2 and x1 > 50 * MIL]
        tops, others = ([length for top, length in level if top is wanted] for wanted in (True, False))
        self.assertEqual(len(tops), plan["tuning"]["loops"])
        self.assertEqual(set(tops), {3 * self.W})
        self.assertEqual((plan["tuning"]["top"], plan["tuning"]["tops"]), (3 * self.W, 3))
        # And so is the line between two of them; what comes before and after them is longer
        self.assertEqual(sorted(others)[:len(tops) - 1], [3 * self.W] * (len(tops) - 1))

    def test_a_narrow_gap_gives_way_before_the_side_gets_shorter_than_the_width(self):
        tuning = self.matched(self.staggered(20), mils((1200, 25)), w=8 * MIL, g=4 * MIL)["tuning"]
        self.assertGreater(tuning["gaps"], 2)
        self.assertLess(tuning["gaps"], 3)

    def test_without_room_higher_loops_and_then_shorter_tops(self):
        for radius in (0, 20 * MIL):
            seen = []
            for far in range(600, 150, -10):
                start, way = self.staggered(30), mils((far, 25))
                try:
                    tuning = self.matched(start, way, radius=radius)["tuning"]
                except diff_pair.PairError as error:
                    # Not with the lines more than 3 times their gap apart, but what would fit is said
                    self.assertRegex(str(error), "loops? 14 mil high.* tune_height of .* would fit, but .* 3[.][0-9] times")
                    break
                self.assertLessEqual(tuning["gaps"], 3.01)
                if tuning["tops"] < 3:
                    # Longer ones do not fit there, however high within the limit
                    longer = tuple(top for top in diff_pair.LOOP_TOPS if top > tuning["tops"])
                    with mock.patch.object(diff_pair, "LOOP_TOPS", longer), self.assertRaises(diff_pair.PairError):
                        self.matched(start, way, radius=radius)
                seen.append((tuning["tops"], tuning["gaps"]))
            else:
                self.fail("there was always room")
            self.assertEqual(seen[0][0], 3)
            self.assertLess(seen[0][1], 2.2)
            self.assertEqual([top for top, _ in seen], sorted((top for top, _ in seen), reverse=True))
            self.assertGreater(max(gap for top, gap in seen if top == 3), 2.3)
            self.assertEqual(seen[-1][0], 2)

    def test_with_arcs(self):
        for radius in (20 * MIL, 60 * MIL):
            plan = self.matched(self.staggered(20), mils((900, 25)), radius=radius, height=10 * MIL)
            arcs = [s["radius"] for s in plan["n_pieces"] if s["kind"] == "arc"]
            # Two at the pads and four for each loop
            self.assertEqual(len(arcs), 2 + 4 * plan["tuning"]["loops"])
            self.assertLessEqual(max(arcs), radius)
            # Two arcs share the side of a loop
            self.assertAlmostEqual(min(arcs), min(plan["tuning"]["height"] / math.sqrt(2), 1.5 * self.W) / math.tan(math.pi / 8),
                                   delta=2)

    def test_a_large_loop_has_the_radius_asked_for(self):
        plan = self.matched(self.staggered(40), mils((900, 25)), radius=10 * MIL, height=30 * MIL)
        self.assertEqual({s["radius"] for s in plan["n_pieces"][3:] if s["kind"] == "arc"}, {10 * MIL})

    def test_all_eight_directions(self):
        for radius in (0, 30 * MIL):
            for turn in range(8):
                ahead, left = diff_pair.DIRS[turn], diff_pair.DIRS[(turn + 2) % 8]
                size = math.hypot(*ahead)
                def at(along, across):
                    return tuple(round((ahead[i] * along + left[i] * across) * MIL / size) for i in (0, 1))
                for by in (-20, 20):
                    pad = (60 * MIL, 30 * MIL, turn * 45)
                    start = {"p": at(by, 25), "n": at(0, -25), "p_pad": pad, "n_pad": pad, "exit": ""}
                    plan = self.matched(start, [at(800, 0)], radius=radius, height=8 * MIL)
                    self.assertEqual(plan["tuning"]["line"], "p" if by > 0 else "n", (turn, by))
                    self.assertGreaterEqual(plan["tuning"]["loops"], 2)

    def test_loops_are_where_the_lengths_part(self):
        reach = 15 / 0.0254 * MIL
        pads, level = end((0, 50), (0, 0)), end((2000, 50), (2000, 0))
        # At the start, at the end, and with a right angle in the middle of a long route
        plan = self.matched(self.staggered(20), mils((1000, 25)), level)
        self.assertLess(plan["tuning"]["to"][0], reach)
        plan = self.matched(pads, mils((1000, 25)), end((2020, 50), (2000, 0)))
        self.assertGreater(plan["tuning"]["from"][0], 1970 * MIL - reach)
        above = end((975, 2000), (1025, 2000), (40 * MIL, 60 * MIL, 0))
        plan = self.matched(pads, mils((1000, 25), (1000, 1025)), above)
        self.assertEqual(plan["tuning"]["line"], "p")
        for x, y in (plan["tuning"]["from"], plan["tuning"]["to"]):
            self.assertLess(abs(x - 1000 * MIL) + abs(y - 25 * MIL), reach + 40 * MIL)
        self.assertLess(math.dist(plan["tuning"]["mismatch_at"], (1000 * MIL, 25 * MIL)), 60 * MIL)
        self.assertLessEqual(plan["tuning"]["distance"], reach)
        # The greater part counts: 30 at the end against 10 at the start
        plan = self.matched(self.staggered(10), mils((1000, 25)), end((2030, 50), (2000, 0), exit="left"))
        self.assertGreater(plan["tuning"]["from"][0], 1970 * MIL - reach)
        # What is lost at one end and won back at the other needs no loops
        plan = self.matched(self.staggered(20), mils((1000, 25)), end((1980, 50), (2000, 0)))
        self.assertEqual((plan["tuning"]["loops"], plan["tuning"]["reason"]), (0, "equal"))

    def test_goes_on_behind_a_corner(self):
        # 150 mil of straight line before the corner do not take all the loops
        plan = self.matched(self.staggered(40), mils((200, 25), (700, 525)), height=8 * MIL)
        self.assertLess(plan["tuning"]["from"][0], 200 * MIL)
        self.assertGreater(plan["tuning"]["to"][1], 60 * MIL)

    def test_no_loop_inside_a_bend_too_narrow_for_it(self):
        # Up and back 70 mil away: a loop 53 mil high between the two would nearly touch the way back
        way = mils((500, 25), (500, 95), (300, 95))
        plan = self.matched(end((0, 50), (0, 0)), way, outward=False, height=55 * MIL)
        self.assertGreater(plan["tuning"]["height"], 50 * MIL)
        self.assertLess(plan["tuning"]["to"][0], 330 * MIL)
        # 200 mil away it fits next to the corner
        way = mils((500, 25), (500, 225), (300, 225))
        plan = self.matched(end((0, 50), (0, 0)), way, outward=False, height=55 * MIL)
        self.assertGreater(max(plan["tuning"]["from"][0], plan["tuning"]["to"][0]), 400 * MIL)

    def test_no_room_says_what_is_missing_and_what_fits(self):
        for radius, far in ((0, 220), (20 * MIL, 240)):
            start, way = self.staggered(30), mils((far, 25))
            with self.assertRaisesRegex(diff_pair.PairError, "room for [1-9] loops? 7 mil high") as caught:
                self.matched(start, way, radius=radius, height=7 * MIL)
            text = str(caught.exception)
            plain = diff_pair.plan_pair(start, way, None, self.W, self.G, 0, radius)
            loop = diff_pair._Loop(7 * MIL, self.W, radius).gain * int(text.split("room for ")[1][0])
            missing = float(text.split(" mil would still be missing")[0].split()[-1])
            self.assertAlmostEqual(missing, (plain["p_length"] - plain["n_length"] - loop) / MIL, delta=0.001)
            height = float(text.split("tune_height of ")[1].split()[0])
            self.assertGreater(height, 7)
            plan = self.matched(start, way, radius=radius, height=round(height * MIL))
        with self.assertRaisesRegex(diff_pair.PairError, "No other tune_height fits"):
            self.matched(self.staggered(30), mils((100, 25)))

    def test_on_a_far_straight_only_where_there_is_no_room_nearer(self):
        # Short steps next to the pads, a long straight line only after 15 mm
        way = mils(*((80 * i + 80, 25 + 80 * ((i + 1) // 2)) for i in range(10)), (2500, 425))
        reach = 15 / 0.0254 * MIL
        for height in (0, 8 * MIL):
            plan = self.matched(self.staggered(60), way, height=height)
            self.assertGreater(plan["tuning"]["distance"], reach)
            # No further than they have to be: some are on the steps, or at the start of the long line
            self.assertLess(plan["tuning"]["from"][0], 900 * MIL)
            self.assertLess(plan["tuning"]["to"][0], 1400 * MIL)
            self.assertLessEqual(plan["tuning"]["gaps"], 3)
            if not height:
                # As few as may be, to end nearer
                self.assertGreater(plan["tuning"]["gaps"], 2.5)
                self.assertEqual(plan["tuning"]["tops"], 2)
        self.assertLessEqual(self.matched(self.staggered(10), way)["tuning"]["distance"], reach)
        plan = self.matched(self.staggered(60), way, height=8 * MIL, at=(1500 * MIL, 425 * MIL))
        self.assertGreater(plan["tuning"]["distance"], reach)

    def test_tune_at(self):
        way = mils((1000, 25), (1000, -950))
        plan = self.matched(self.staggered(20), way, at=(990 * MIL, -550 * MIL))
        ends = plan["tuning"]["from"][1], plan["tuning"]["to"][1]
        self.assertAlmostEqual(sum(ends) / 2, -550 * MIL, delta=50)
        self.assertGreater(plan["tuning"]["distance"], 1300 * MIL)
        # Next to the end of the straight line the loops are as near as they can be
        plan = self.matched(self.staggered(20), way, at=(1000 * MIL, -1000 * MIL))
        self.assertAlmostEqual(plan["tuning"]["to"][1], -935 * MIL, delta=200)
        with self.assertRaisesRegex(diff_pair.PairError, "nearest to tune_at .* tune_height of"):
            self.matched(self.staggered(30), mils((220, 25)), at=(200 * MIL, 25 * MIL), height=7 * MIL)

    def test_tolerance(self):
        for tolerance, loops in ((200000, False), (199999, True), (0, True)):
            plan = self.matched(self.staggered(20), mils((900, 25)), tolerance=tolerance)
            self.assertEqual(bool(plan["tuning"]["loops"]), loops)
            self.assertEqual(plan["tuning"].get("reason"), None if loops else "tolerance")

    def test_no_more_loops_than_the_tolerance_takes(self):
        def loops(by, tolerance, **more):
            tuning = self.matched(self.staggered(by), mils((900, 25)), tolerance=round(tolerance * MIL), **more)["tuning"]
            return tuning["loops"], round(tuning["added"] / MIL, 1)

        # 0.1 mil over the tolerance: one loop, with sides 1.5 widths long
        self.assertEqual(loops(20.1, 20), (1, 4.4))
        self.assertEqual(loops(20, 0)[1], 20)
        # What is over nine tenths of it
        self.assertEqual(loops(30, 20)[1], 12)
        self.assertLess(loops(30, 20)[0], loops(30, 0)[0])
        self.assertEqual(loops(30, 20, radius=20 * MIL)[1], 12)
        # Never longer than the other line
        self.assertEqual(loops(3.5, 1), (1, 3.5))

    def test_no_room_says_what_the_tolerance_takes(self):
        with self.assertRaises(diff_pair.PairError) as raised:
            self.matched(self.staggered(60), mils((130, 25)), tolerance=20 * MIL)
        self.assertIn("is 60 mil shorter", str(raised.exception))
        self.assertIn("would still be missing to be within the tolerance", str(raised.exception))

    def test_less_than_the_smallest_loop_adds_is_left(self):
        # sides of one width: 3.54 mil high, 2.93 mil more line
        plan = self.matched(self.staggered(2.9), mils((900, 25)))
        self.assertEqual((plan["tuning"]["loops"], plan["tuning"]["reason"]), (0, "small"))
        self.assertAlmostEqual(plan["tuning"]["least"], 29289, delta=100)
        self.assertAlmostEqual(plan["tuning"]["least_height"], 35355, delta=101)
        self.assertEqual(self.matched(self.staggered(3), mils((900, 25)))["tuning"]["loops"], 1)
        # A lower loop when asked for
        tuning = self.matched(self.staggered(2.9), mils((900, 25)), height=round(2.5 * MIL))["tuning"]
        self.assertEqual((tuning["loops"], tuning["short_sides"]), (2, True))

    def test_no_loops_on_a_piece_of_another_width(self):
        plan = diff_pair.plan_pair(self.staggered(20), mils((900, 25)), None, self.W, self.G)
        pieces = plan["n_pieces"]
        x, y = pieces[-1]["from"]
        # The line is wider for its first 300 mil
        pieces[-1:] = [{**pieces[-1], "to": (x + 300 * MIL, y), "width": 2 * self.W},
                       {**pieces[-1], "from": (x + 300 * MIL, y)}]
        runs = [((x, 25 * MIL), (900 * MIL, 25 * MIL), 0, True)]
        diff_pair._match_lengths(plan, runs, True, self.W, self.W + self.G, 0)
        self.assertGreaterEqual(plan["tuning"]["from"][0], x + 325 * MIL)
        self.assertAlmostEqual(self.length(plan["n_pieces"]), self.length(plan["p_pieces"]), delta=1000)

    def test_without_match_the_plan_has_no_tuning(self):
        plan = diff_pair.plan_pair(self.staggered(20), mils((900, 25)), None, self.W, self.G)
        self.assertEqual(sorted(plan), ["end_converge", "n", "n_length", "n_pieces", "p", "p_length", "p_pieces",
                                        "start_converge"])
        self.assertEqual((len(plan["p"]), len(plan["n"])), (3, 3))

    def test_random_pairs(self):
        rng = random.Random(11)
        with_loops = 0
        for i in range(120):
            w, g = rng.randint(3 * MIL, 8 * MIL), rng.randint(4 * MIL, 10 * MIL)
            a, b = rng.randint(20 * MIL, 60 * MIL), rng.randint(20 * MIL, 60 * MIL)
            start = {"p": (rng.randint(-25 * MIL, 25 * MIL), a), "n": (0, 0), "p_pad": PAD, "n_pad": PAD, "exit": ""}
            way = [(rng.randint(100 * MIL, 900 * MIL), rng.randint(-600 * MIL, 600 * MIL)) for _ in range(2)]
            x, y = 1300 * MIL + rng.randint(0, 99), rng.randint(-600 * MIL, 600 * MIL)
            stop = rng.choice([None, {"p": (x + rng.randint(-25 * MIL, 25 * MIL), y + b), "n": (x, y), "p_pad": PAD,
                                      "n_pad": PAD, "exit": ""}])
            radius = rng.choice([0, rng.randint(w + g, 60 * MIL)])
            height = rng.choice([0, rng.randint(5 * MIL, 25 * MIL)])
            try:
                plan = self.matched(start, way, stop, w, g, radius, spacing=i % 4 == 0, height=height)
            except diff_pair.PairError:
                continue
            if plan["tuning"]["loops"]:
                with_loops += 1
                self.assertLessEqual(plan["tuning"]["distance"], 15 / 0.0254 * MIL)
                if height:
                    self.assertLessEqual(plan["tuning"]["height"], height * 1.01 + 1)
        self.assertGreater(with_loops, 30)


def mm(v):
    return round(v / 0.0254 * MIL)


class UncoupledLengthTest(unittest.TestCase):
    W, G = 5 * MIL, 7 * MIL

    def apart(self, plan, sizes=None):
        return diff_pair.uncoupled_length(plan, sizes or [(self.W, self.G)]) / MIL

    @staticmethod
    def lines(p, n, width=5 * MIL):
        return {f"{name}_pieces": [{"kind": "track", "width": width, "from": a, "to": b} for a, b in zip(line, line[1:])]
                for name, line in (("p", mils(*p)), ("n", mils(*n)))}

    def test_only_what_is_further_apart_than_the_gap_counts(self):
        straight = [(0, 0), (1000, 0)]
        self.assertEqual(self.apart(self.lines([(0, 12), (1000, 12)], straight)), 0)
        self.assertAlmostEqual(self.apart(self.lines([(0, 13), (1000, 13)], straight)), 2000, delta=0.01)
        # One line runs on alone: from 100 mil on, but for the bit still 12 mil from the end of the other
        self.assertAlmostEqual(self.apart(self.lines([(0, 12), (100, 12)], straight)), 900, delta=3)
        # A step of 10 mil away and back again, 200 mil long, seen from both lines
        step = [(0, 12), (400, 12), (410, 22), (590, 22), (600, 12), (1000, 12)]
        self.assertAlmostEqual(self.apart(self.lines(step, straight)), 180 + 2 * 14.14 + 200, delta=8)

    def test_loops_add_to_it(self):
        start = MatchLengthsTest.staggered(20)
        plain, one, all_of_them = (diff_pair.plan_pair(start, mils((900, 25)), None, self.W, self.G, match=match)
                                   for match in (None, {"tolerance": 19 * MIL}, {}))
        self.assertEqual(one["tuning"]["loops"], 1)
        self.assertGreater(self.apart(one), self.apart(plain) + 20)
        self.assertGreater(self.apart(all_of_them), self.apart(one) + 20 * (all_of_them["tuning"]["loops"] - 1))

    def test_a_corner_with_arcs_is_coupled(self):
        def pair(*way):
            return diff_pair.plan_pair(end((0, 6), (0, -6), (5 * MIL, 5 * MIL, 0)), mils(*way), None, self.W, self.G,
                                       radius=40 * MIL)
        self.assertLess(self.apart(pair((400, 0), (400, 400))), 1)

    def test_every_width_has_its_gap(self):
        wide = self.lines([(0, 18), (1000, 18)], [(0, 0), (1000, 0)], 8 * MIL)
        self.assertEqual(self.apart(wide, [(self.W, self.G), (8 * MIL, 10 * MIL)]), 0)
        self.assertGreater(self.apart(wide, [(self.W, 10 * MIL), (8 * MIL, 7 * MIL)]), 1900)


class WidthChangesTest(unittest.TestCase):
    """changes: another width and gap from a taper on."""

    THIN, THICK = (mm(0.10), mm(0.20)), (mm(0.12), mm(0.20))

    @staticmethod
    def change(at, size, length=mm(0.5)):
        return {"at": tuple(v * MIL for v in at), "width": size[0], "gap": size[1], "length": length}

    @staticmethod
    def taper(pieces, change):
        """The pieces of a line between the two ends of a taper."""
        (x1, y1), (x2, y2) = change["from"], change["to"]
        size = math.hypot(x2 - x1, y2 - y1)

        def along(p):
            return ((p[0] - x1) * (x2 - x1) + (p[1] - y1) * (y2 - y1)) / size

        def beside(p):
            return abs((p[1] - y1) * (x2 - x1) - (p[0] - x1) * (y2 - y1)) / size
        return [(piece, along(piece["from"]), along(piece["to"])) for piece in pieces if piece["kind"] == "track"
                and along(piece["from"]) > -2 and along(piece["to"]) < size + 2 and along(piece["to"]) > along(piece["from"])
                and beside(piece["from"]) < 40 * MIL], size

    def plan(self, way, size, changes, start=None, stop=None, radius=0, chamfer=0, match=None):
        """The plan, with every taper in it measured."""
        start = start or end((0, 50), (0, 0))
        plan = diff_pair.plan_pair(start, way, stop, *size, chamfer, radius, match, changes)
        sizes = [size] + [(c["width"], c["gap"]) for c in changes]
        for name in "pn":
            pieces = plan[f"{name}_pieces"]
            self.assertEqual(pieces[0]["from"], start[name])
            if stop:
                self.assertEqual(pieces[-1]["to"], stop[name])
            for a, b in zip(pieces, pieces[1:]):
                self.assertEqual(a["to"], b["from"])
                self.assertLessEqual(abs(a["width"] - b["width"]),
                                     max(abs(s[0] - t[0]) for s in sizes for t in sizes) / 10 + 1)
            self.assertEqual(plan[name], [s["from"] + s["to"] for s in pieces if s["kind"] == "track"])
            self.assertAlmostEqual(plan[f"{name}_length"], MatchLengthsTest.length(pieces), delta=1)
        self.assertEqual(len(plan["width_changes"]), len(changes))
        for change, asked, (w1, g1), (w2, g2) in zip(plan["width_changes"], changes, sizes, sizes[1:]):
            self.assertEqual((change["width"], change["gap"]), ((w1, w2), (g1, g2)))
            lines = [self.taper(plan[f"{name}_pieces"], change) for name in "pn"]
            self.assertAlmostEqual(lines[0][1], asked["length"], delta=2)
            for line, size in lines:
                self.assertEqual([piece["width"] for piece, _, _ in line],
                                 [round(w1 + (w2 - w1) * (k + 0.5) / 10) for k in range(10)])
                for k, (_, a, b) in enumerate(line):
                    self.assertAlmostEqual(a, size * k / 10, delta=2)
                    self.assertAlmostEqual(b, size * (k + 1) / 10, delta=2)
            u = [(b - a) / size for a, b in zip(change["from"], change["to"])]
            for k, ((p, _, _), (n, _, _)) in enumerate(zip(lines[0][0], lines[1][0])):
                for part in (0, 0.5, 1):
                    a, b = ([v + (w - v) * part for v, w in zip(s["from"], s["to"])] for s in (p, n))
                    centre = [v + e * size * (k + part) / 10 for v, e in zip(change["from"], u)]
                    for i in (0, 1):
                        self.assertAlmostEqual((a[i] + b[i]) / 2, centre[i], delta=2)
                    gap = math.dist(a, b) - p["width"]
                    wanted = g1 + (g2 - g1) * (k + part) / 10
                    self.assertGreaterEqual(gap, wanted - 3)
                    self.assertLessEqual(gap, wanted + abs(w2 - w1) / 10 + 3)
        # The copper of the two lines, corners included
        for a in plan["p_pieces"]:
            for b in plan["n_pieces"]:
                self.assertGreaterEqual(closest([a], [b]) - (a["width"] + b["width"]) / 2, min(g for _, g in sizes) - 3)
        return plan

    def sections(self, plan, name="p"):
        """[width, how far the line is from the centre line] on its long straight parts."""
        found = []
        for piece in plan[f"{name}_pieces"]:
            if piece["kind"] == "track" and math.dist(piece["from"], piece["to"]) > 40 * MIL:
                middle = [(a + b) / 2 for a, b in zip(piece["from"], piece["to"])]
                found.append((piece["width"], min(to_piece(middle, s) for s in plan["centre"])))
        return found

    def test_steps_gap_and_centre_line(self):
        for size, after in ((self.THIN, self.THICK), (self.THICK, self.THIN), (self.THIN, (mm(0.16), mm(0.13))),
                            (self.THICK, (mm(0.12), mm(0.25))), (self.THIN, (mm(0.09), mm(0.3)))):
            plan = self.plan(mils((900, 25)), size, [self.change((400, 25), after)])
            change = plan["width_changes"][0]
            self.assertEqual([(a + b) / 2 for a, b in zip(change["from"], change["to"])], [400 * MIL, 25 * MIL])
            self.assertEqual(plan["p_length"], plan["n_length"])
            self.assertEqual([w for w, _ in self.sections(plan)], [size[0], after[0]])
            for (_, off), s in zip(self.sections(plan), (size, after)):
                self.assertAlmostEqual(off, sum(s) / 2, delta=1)
            # Only the pieces of the taper, and one of the thinner line next to it, are at an angle of their own
            for name in "pn":
                angled = [s for s in plan[f"{name}_pieces"] if diff_pair._direction(s["from"], s["to"]) is None]
                self.assertLessEqual(len(angled), 11)
                self.assertLessEqual({s["width"] for s in angled} - {s["width"] for s, _, _ in
                                     self.taper(plan[f"{name}_pieces"], change)[0]}, {min(size[0], after[0])})

    def test_example_widths(self):
        plan = self.plan(mils((900, 25)), self.THIN, [self.change((400, 25), self.THICK)])
        line, size = self.taper(plan["p_pieces"], plan["width_changes"][0])
        self.assertEqual([round(piece["width"] / MIL * 0.0254, 4) for piece, _, _ in line],
                         [0.101, 0.103, 0.105, 0.107, 0.109, 0.111, 0.113, 0.115, 0.117, 0.119])
        self.assertAlmostEqual(size, mm(0.5), delta=1)

    def test_all_eight_directions(self):
        for radius in (0, 30 * MIL):
            for turn in range(8):
                ahead, left = diff_pair.DIRS[turn], diff_pair.DIRS[(turn + 2) % 8]
                size = math.hypot(*ahead)

                def at(along, across):
                    return tuple(round((ahead[i] * along + left[i] * across) * MIL / size) for i in (0, 1))
                pad = (60 * MIL, 30 * MIL, turn * 45)
                start = {"p": at(0, 25), "n": at(0, -25), "p_pad": pad, "n_pad": pad, "exit": ""}
                changes = [{**self.change((0, 0), self.THICK), "at": at(300, 0)},
                           {**self.change((0, 0), self.THIN), "at": at(500, 0)}]
                plan = self.plan([at(800, 0)], self.THIN, changes, start, radius=radius)
                self.assertAlmostEqual(plan["p_length"], plan["n_length"], delta=3)

    def test_at_is_moved_onto_the_centre_line(self):
        exact = self.plan(mils((900, 25)), self.THIN, [self.change((400, 25), self.THICK)])
        self.assertEqual(self.plan(mils((900, 25)), self.THIN, [self.change((400, 34), self.THICK)]), exact)
        # 0.3 mm, 11.8 mil, is the pair's pitch
        with self.assertRaisesRegex(diff_pair.PairError, "width change 1 at 400, 38 mil is 13 mil from .* centre line"):
            self.plan(mils((900, 25)), self.THIN, [self.change((400, 38), self.THICK)])

    def test_corner_after_the_change_has_the_new_pitch(self):
        way = mils((600, 25), (600, 500))
        wide = (mm(0.2), mm(0.3))
        # Cut three pitches from the corner: of the pair behind the change, or before it
        for at, pitch in (((300, 25), sum(wide)), ((600, 300), sum(self.THIN))):
            plan = self.plan(way, self.THIN, [self.change(at, wide)])
            cut = next(s for s in plan["centre"] if diff_pair._direction(s["from"], s["to"]) == 1)
            self.assertAlmostEqual(600 * MIL - cut["from"][0], 3 * pitch, delta=1)
            plan = self.plan(way, self.THIN, [self.change(at, wide)], radius=50 * MIL)
            arcs = [[s for s in plan[f"{name}_pieces"] if s["kind"] == "arc"][-1] for name in "pn"]
            self.assertEqual(arcs[0]["center"], arcs[1]["center"])
            self.assertAlmostEqual(arcs[1]["radius"] - arcs[0]["radius"], pitch, delta=1)
            self.assertAlmostEqual(arcs[1]["radius"] + arcs[0]["radius"], 100 * MIL, delta=2)
            self.assertEqual(arcs[0]["width"], wide[0] if at[0] == 300 else self.THIN[0])

    def test_radius_too_small_for_the_wider_pair_is_refused(self):
        way, change = mils((600, 25), (600, 500)), self.change((300, 25), (mm(0.3), mm(0.3)))
        with self.assertRaisesRegex(diff_pair.PairError, "at least 17.7"):
            self.plan(way, self.THIN, [change], radius=17 * MIL)
        self.plan(way, self.THIN, [change], radius=18 * MIL)

    def test_rigid_flexible_rigid(self):
        stop = end((1500, 450), (1500, 400))
        way = mils((500, 25), (900, 425))
        for radius in (0, 60 * MIL):
            changes = [self.change((300, 25), self.THICK), self.change((700, 225), self.THIN),
                       self.change((1100, 425), self.THICK)]
            plan = self.plan(way, self.THIN, changes, stop=stop, radius=radius)
            self.assertEqual([w for w, _ in self.sections(plan)],
                             [self.THIN[0], self.THICK[0], self.THICK[0], self.THIN[0], self.THIN[0], self.THICK[0]])
            # The end pads get the last size
            self.assertEqual(plan["p_pieces"][-1]["width"], self.THICK[0])
            last = diff_pair.plan_pair(end((0, 50), (0, 0)), way, stop, *self.THICK, 0, radius)
            self.assertEqual(plan["end_converge"], last["end_converge"])
            self.assertEqual(plan["p"][-1][1:], last["p"][-1][1:])
        # Two on one straight part
        plan = self.plan(mils((900, 25)), self.THIN,
                         [self.change((300, 25), self.THICK), self.change((330, 25), self.THIN)])
        self.assertEqual([w for w, _ in self.sections(plan)], [self.THIN[0]] * 2)

    def test_places_that_do_not_fit_are_refused(self):
        def refused(text, *changes, way=((500, 25), (900, 425)), radius=0):
            with self.assertRaisesRegex(diff_pair.PairError, text):
                self.plan(mils(*way), self.THIN, list(changes), radius=radius)
        # A right angle: on the arc, and on what cuts it off
        up = ((500, 25), (500, 500))
        refused("change 1 .* in a corner of the pair", self.change((488, 37), self.THICK), way=up, radius=40 * MIL)
        refused("change 1 .* in a corner of the pair", self.change((482, 43), self.THICK), way=up)
        # The bend is at 500; 19.7 mil of taper, 2 of lead, and the inner line turns 2.4 mil earlier
        refused(r"not enough room for width change 1 .* takes 21.65\d* mil .* reaches 7.\d* mil into a corner",
                self.change((495, 25), self.THICK))
        self.plan(mils((500, 25), (900, 425)), self.THIN, [self.change((487, 25), self.THICK)])
        # 40 mil between two bends
        way = ((500, 25), (540, 65), (900, 65))
        refused(r"takes 86.6\d* mil of straight .* straight for 5\d\.\d* mil there, 3\d\.\d* mil too little",
                self.change((520, 45), self.THICK, mm(2)), way=way)
        refused("into width change 1", self.change((300, 25), self.THICK), self.change((310, 25), self.THIN))
        for first in ((300, 25), (700, 225)):
            refused("change 2 .* comes before width change 1", self.change(first, self.THICK),
                    self.change((200, 25), self.THIN))
        # Where the lines are still converging
        refused("width change 1", self.change((20, 25), self.THICK))

    def loops(self, plan, plain, sizes_at):
        """Checks the loops of a plan against the one without them, and
        returns the width of the line at each loop."""
        name = plan["tuning"]["line"]
        line, old = plan[f"{name}_pieces"], plain[f"{name}_pieces"]
        other = "n" if name == "p" else "p"
        self.assertEqual(plan[f"{other}_pieces"], plain[f"{other}_pieces"])
        self.assertAlmostEqual(MatchLengthsTest.length(line), MatchLengthsTest.length(plan[f"{other}_pieces"]), delta=1000)
        for change in plan["width_changes"]:
            self.assertEqual(self.taper(line, change), self.taper(old, change))
        # The copper and, for each point, the width the line has there without loops
        points = MatchLengthsTest.points(line, 3 * MIL)
        nearest = [min(old, key=lambda s: to_piece(p[:2], s)) for p in points]
        off = [to_piece(p[:2], s) for p, s in zip(points, nearest)]
        found = []
        for i, a in enumerate(points):
            w = nearest[i]["width"]
            if off[i] <= w / 4:
                continue
            self.assertIn(w, sizes_at)
            if off[i - 1] <= nearest[i - 1]["width"] / 4:
                found.append(w)
            for b in points:
                if abs(b[2] - a[2]) > 1.35 * math.dist(a[:2], b[:2]) + w:
                    row = min(old, key=lambda s: to_piece(b[:2], s)) is nearest[i]
                    self.assertGreaterEqual(math.dist(a[:2], b[:2]), (2 if row else 5) * w - 5)
            # Clear of every taper
            for change in plan["width_changes"]:
                for piece, _, _ in self.taper(line, change)[0]:
                    self.assertGreaterEqual(to_piece(a[:2], piece), 5 * w - 5)
        return found

    def test_with_loops(self):
        start = end((-24, 50), (0, 0), exit="right")
        wide, way = (mm(0.2), mm(0.2)), mils((1200, 25))
        for radius in (0, 20 * MIL):
            for size, after, at in ((self.THIN, wide, 160), (wide, self.THIN, 160), (self.THIN, self.THICK, 100),
                                    (self.THIN, self.THICK, 60)):
                changes = [self.change((at, 25), after)]
                plain = self.plan(way, size, changes, start, radius=radius)
                plan = self.plan(way, size, changes, start, radius=radius, match={})
                self.assertFalse(plan["tuning"]["short_sides"])
                widths = self.loops(plan, plain, {size[0], after[0]})
                self.assertEqual(len(widths), plan["tuning"]["loops"])
                self.assertEqual(plan["tuning"]["width"], max(widths))
                # Sides of one width where the line is widest
                self.assertGreaterEqual(plan["tuning"]["height"] * math.sqrt(2) + 2, max(widths))
        # Loops on both sides of the taper, each as wide as the line there
        self.assertEqual(set(self.loops(*[self.plan(way, self.THIN, [self.change((160, 25), self.THICK)], start, match=m)
                                          for m in ({}, None)], {self.THIN[0], self.THICK[0]})),
                         {self.THIN[0], self.THICK[0]})
        # Where they are asked for
        for x, w in ((300, self.THIN[0]), (900, wide[0])):
            changes = [self.change((600, 25), wide)]
            plan = self.plan(way, self.THIN, changes, start, match={"at": (x * MIL, 25 * MIL)})
            self.assertEqual(set(self.loops(plan, self.plan(way, self.THIN, changes, start), {w})), {w})

    def test_random_pairs(self):
        rng = random.Random(13)
        done = with_loops = 0
        for i in range(260):
            size, after = ((rng.randint(3 * MIL, 8 * MIL), rng.randint(4 * MIL, 10 * MIL)) for _ in range(2))
            a, b, y = rng.randint(30, 60), rng.randint(30, 60), rng.randint(-600, 600)
            start = end((rng.randint(-25, 25), a), (0, 0), exit="right")
            way = [(rng.randint(300 * MIL, 500 * MIL), a * MIL // 2),
                   (rng.randint(700 * MIL, 900 * MIL), rng.randint(-600 * MIL, 600 * MIL))]
            stop = rng.choice([None, end((1300, y + b), (1300, y))])
            changes = [self.change((rng.randint(100, 250), a / 2), after)]
            if rng.random() < 0.5:
                changes.append({**self.change((0, 0), size), "at": way[1] if stop is None else
                                (way[1][0] - 100 * MIL, way[1][1])})
            radius = rng.choice([0, rng.randint(20 * MIL, 60 * MIL)])
            try:
                plan = self.plan(way, size, changes, start, stop, radius,
                                 match=rng.choice([None, {}, {"height": 12 * MIL}]))
            except diff_pair.PairError:
                continue
            done += 1
            with_loops += bool(plan.get("tuning", {}).get("loops"))
        self.assertGreater(done, 60)
        self.assertGreater(with_loops, 20)


class RouteDiffPairTest(unittest.TestCase):
    """The tool with Altium's side answered here."""

    def call(self, replies, **kwargs):
        sent = []

        async def bridge(command, params, *args, **kw):
            sent.append(params)
            reply = replies[params["geometry"]]
            return (reply(params) if callable(reply) else reply), None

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
        self.assertNotIn("pieces", sent[1])
        self.assertNotIn("arcs", reply["p"])

    def test_corner_radius_sends_pieces(self):
        made = {"origin_x": 0, "origin_y": 0, "violations": [], "pairs_checked": 3,
                "created": [f"arc|Top Layer|D_P||{250 * MIL}|{65 * MIL}|{34 * MIL}|270000|0|{5 * MIL}|0"]}
        reply, sent = self.call({"pair": self.pads(), "route": made}, start=["J1-1", "J1-2"],
                                waypoints=[[290, 25], [290, 400]], corner_radius=40)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["refs"], [f"arc|Top Layer|{250 * MIL}|{65 * MIL}|{34 * MIL}"])
        self.assertEqual(sent[1]["tracks"], "")
        pieces = sent[1]["pieces"].split("~")
        for line, net, radius in ((pieces[:len(pieces) // 2], "D_P", 34), (pieces[len(pieces) // 2:], "D_N", 46)):
            # out of the pad, two arcs to the gap, along, round the corner, on
            self.assertEqual("".join(s[0] for s in line), "TAATAT")
            self.assertTrue(all(s.startswith(("T|Top Layer|50000|", "A|Top Layer|50000|")) for s in line), line)
            self.assertTrue(all(s.split("|", 7 + (s[0] == "A"))[-1] == net for s in line), line)
            self.assertEqual(line[-2], f"A|Top Layer|50000|{250 * MIL}|{65 * MIL}|{radius * MIL}|270000|0|{net}")
            self.assertEqual(line[-1], f"T|Top Layer|50000|{(250 + radius) * MIL}|{65 * MIL}|"
                                       f"{(250 + radius) * MIL}|{400 * MIL}|{net}")
        self.assertEqual(reply["p"]["arcs"][-1],
                         {"center": [250, 65], "radius": 34, "start_angle": 270, "end_angle": 0, "width": 5})
        self.assertEqual(len(reply["n"]["arcs"]), 3)

    def test_corner_radius_in_mm(self):
        reply, _ = self.call({"pair": self.pads()}, start=["J1-1", "J1-2"], waypoints=[[7.62, 0.635], [7.62, 10.16]],
                             corner_radius=1.016, unit="mm", dry_run=True)
        self.assertAlmostEqual(reply["p"]["arcs"][-1]["radius"], 34 * 0.0254, places=3)

    def test_radius_with_no_corner_to_round_sends_tracks(self):
        answer = self.pads()
        answer["located"] = [f"pad|0|{y * MIL}|1|{30 * MIL}|{6 * MIL}|0|Top Layer|{net}"
                             for net, y in (("D_P", 12), ("D_N", 0))]
        made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": []}
        _, sent = self.call({"pair": answer, "route": made}, start=["J1-1", "J1-2"], waypoints=[[400, 6]],
                            corner_radius=40)
        self.assertEqual(sent[1]["tracks"], f"Top Layer|0|{12 * MIL}|{400 * MIL}|{12 * MIL}|D_P~"
                                            f"Top Layer|0|0|{400 * MIL}|0|D_N")

    def test_radius_and_chamfer_together_are_refused(self):
        reply, _ = self.call({"pair": self.pads()}, start=["J1-1", "J1-2"], waypoints=[[400, 25]],
                             corner_radius=40, corner_chamfer=20)
        self.assertFalse(reply["success"])
        self.assertIn("not both", reply["error"])

    def test_match_lengths_takes_the_tolerance_from_the_rule(self):
        ask = {"start": ["J1-1", "J1-2"], "waypoints": [[900, 25]], "match_lengths": True, "dry_run": True}

        def tuning(matched, **kwargs):
            answer = self.pads()
            # D_P starts 20 mil further back
            answer["located"][0] = answer["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
            if matched is not None:
                answer["matched"] = matched
            reply, sent = self.call({"pair": answer}, **{**ask, **kwargs})
            self.assertTrue(reply["success"], reply)
            return reply, sent

        within = f"{25 * MIL}|1|0|MatchedLengths_Pair"
        reply, sent = tuning([within] * 2)
        self.assertEqual(sent[0]["matched"], "true")
        self.assertEqual((reply["length_difference"], reply["tuning"]["loops"]), (20, 0))
        self.assertEqual((reply["tuning"]["tolerance"], reply["tuning"]["tolerance_from"]),
                         (25, "rule MatchedLengths_Pair"))
        self.assertIn("tolerance", reply["tuning"]["note"])
        # The tighter one, and only a length that is meant for the two lines of a pair
        for matched, said in (([within, f"{10 * MIL}|1|0|Tight"], "rule Tight"),
                              ([f"{25 * MIL}|0|0|Groups"] * 2, "Groups compares pairs"),
                              ([f"{25 * MIL}|1|1|Delays"] * 2, "Delays gives its tolerance as a delay"),
                              ([within, ""], "only one of the two lines"),
                              (["", ""], "no matched lengths rule"),
                              (["unread", "unread"], "could not be read"),
                              (None, "could not be read")):
            reply, _ = tuning(matched)
            self.assertIn(said, reply["tuning"]["tolerance_from"])
            self.assertEqual(reply["tuning"]["tolerance"], 10 if "Tight" in said else 0)
            self.assertGreater(reply["tuning"]["loops"], 0)
            # Up to nine tenths of the tolerance stay
            self.assertAlmostEqual(reply["length_difference"], 9 if "Tight" in said else 0, delta=0.1)
        # A tolerance given is used, and the rule not read
        reply, sent = tuning(None, tolerance=22)
        self.assertNotIn("matched", sent[0])
        self.assertEqual((reply["tuning"]["loops"], reply["tuning"]["tolerance"]), (0, 22))
        self.assertIn("parameter", reply["tuning"]["tolerance_from"])

    def test_uncoupled_length_and_its_limit(self):
        ask = {"start": ["J1-1", "J1-2"], "waypoints": [[900, 25]], "dry_run": True}

        def uncoupled(limits, **kwargs):
            answer = {**self.pads(), "matched": ["", ""]}
            answer["located"][0] = answer["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
            if limits is not None:
                answer["uncoupled"] = limits
            reply, _ = self.call({"pair": answer}, **{**ask, **kwargs})
            self.assertTrue(reply["success"], reply)
            return reply["uncoupled"]

        plain = uncoupled([f"{500 * MIL}|DiffPairs"] * 2)
        self.assertEqual((plain["limit"], plain["rule"]), (500, "DiffPairs"))
        self.assertGreater(plain["estimate"], 0)
        self.assertNotIn("note", plain)
        loops = uncoupled([f"{500 * MIL}|DiffPairs", f"{100 * MIL}|Tight|er"], match_lengths=True)
        self.assertGreater(loops["estimate"], plain["estimate"])
        self.assertEqual((loops["limit"], loops["rule"]), (100, "Tight|er"))
        for said in ("may", "(100.0,", "larger tolerance"):
            self.assertIn(said, loops["note"])
        # Too long without loops too, but then they are not the reason
        self.assertNotIn("tolerance", uncoupled([f"{MIL}|DiffPairs"] * 2)["note"])
        self.assertEqual(uncoupled([f"{12.7 / 0.0254 * MIL:.0f}|DiffPairs"] * 2, unit="mm",
                                   waypoints=[[22.86, 0.635]])["limit"], 12.7)
        for limits in (None, ["", ""], ["unread", "unread"], ["0|DiffPairs"] * 2):
            reply = uncoupled(limits)
            self.assertNotIn("limit", reply)
            self.assertIn("not found", reply["limit_note"])

    def test_uncoupled_length_checked_by_altium(self):
        def uncoupled(answer, limit=500, **kwargs):
            pair = {**self.pads(), "matched": ["", ""], "uncoupled": [f"{limit * MIL}|DiffPairs"] * 2}
            pair["located"][0] = pair["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
            made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": [], "pairs_checked": 3}
            if answer is not None:
                made["uncoupled"] = answer
            reply, _ = self.call({"pair": pair, "route": made},
                                 **{"start": ["J1-1", "J1-2"], "waypoints": [[900, 25]], **kwargs})
            self.assertTrue(reply["success"], reply)
            return reply["uncoupled"]

        # Altium's answer counts, not the estimate, which is over the limit here
        good = uncoupled("ok|DiffPairs", limit=1)
        self.assertGreater(good["estimate"], good["limit"])
        self.assertTrue(good["within_limit"])
        self.assertNotIn("note", good)
        over = "over|Diff|Pairs|[Uncoupled Length = 16.592mm], [Maximum Uncoupled Length = 12.7mm]"
        bad = uncoupled(over, match_lengths=True)
        self.assertEqual((bad["within_limit"], bad["rule"]), (False, "Diff|Pairs"))
        self.assertAlmostEqual(bad["length"], 653.2283, places=3)
        for said in ("[Uncoupled Length = 16.592mm]", "larger tolerance", "Rules To Check"):
            self.assertIn(said, bad["note"])
        self.assertNotIn("tolerance", uncoupled(over)["note"])
        self.assertEqual(uncoupled(over.replace("16.592mm", "16,592 mm"), unit="mm", waypoints=[[22.86, 0.635]])["length"],
                         16.592)
        self.assertEqual(uncoupled("over|DiffPairs|[Uncoupled Length = 600mil]")["length"], 600)
        self.assertNotIn("length", uncoupled("over|DiffPairs|[no number]"))
        for answer, said in (("nopair", "no differential pair"), ("norule", "no enabled rule"), ("unread", "failed"),
                             (None, "failed")):
            reply = uncoupled(answer)
            self.assertNotIn("within_limit", reply)
            self.assertIn(said, reply["check_note"])
        # Not asked without check
        self.assertNotIn("check_note", uncoupled(None, check=False))

    def test_match_lengths_reply_and_copper(self):
        answer = {**self.pads(), "matched": ["", ""]}
        answer["located"][0] = answer["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
        made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": [], "pairs_checked": 3}
        ask = {"start": ["J1-1", "J1-2"], "waypoints": [[900, 25]], "match_lengths": True, "tune_height": 7}
        reply, sent = self.call({"pair": answer, "route": made}, **ask)
        self.assertTrue(reply["success"], reply)
        tuning = reply["tuning"]
        self.assertEqual((tuning["loops"], tuning["line"], tuning["difference_before"]), (4, "n", 20))
        self.assertAlmostEqual(tuning["height"], 20 / 4 / (2 * math.sqrt(2) - 2), places=2)
        self.assertAlmostEqual(tuning["added"], 20, places=1)
        self.assertAlmostEqual(tuning["length_before"] + tuning["added"], reply["n"]["length"], places=3)
        self.assertEqual(tuning["from"][1], 19)
        self.assertGreater(tuning["to"][0], tuning["from"][0])
        self.assertAlmostEqual(tuning["gap_in_loops"], tuning["height"] + 7, places=3)
        self.assertEqual(tuning["top"], 15)
        self.assertNotIn("note", tuning)
        sent_tracks = [t.split("|") for t in sent[1]["tracks"].split("~")]
        for name, net in (("p", "D_P"), ("n", "D_N")):
            self.assertEqual([[int(v) / MIL for v in t[1:5]] for t in sent_tracks if t[5] == net], reply[name]["tracks"])
        # the same without the copper
        planned, sent = self.call({"pair": answer}, dry_run=True, **ask)
        self.assertEqual(planned["tuning"], tuning)
        self.assertEqual(len(sent), 1)
        # with arcs, in mm
        planned, _ = self.call({"pair": answer}, start=["J1-1", "J1-2"], waypoints=[[22.86, 0.635]], unit="mm",
                               corner_radius=0.635, match_lengths=True, tune_height=0.2, tune_at=[15, 0], dry_run=True)
        self.assertGreater(len(planned["n"]["arcs"]), 4)
        self.assertAlmostEqual((planned["tuning"]["from"][0] + planned["tuning"]["to"][0]) / 2, 15, places=2)
        self.assertLessEqual(planned["tuning"]["height"], 0.202)

    def test_loops_outside_the_usual_limits_are_noted(self):
        answer = {**self.pads(), "matched": ["", ""]}
        answer["located"][0] = answer["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
        ask = {"start": ["J1-1", "J1-2"], "waypoints": [[900, 25]], "match_lengths": True, "dry_run": True}
        reply, _ = self.call({"pair": answer}, tune_height=3, **ask)
        self.assertIn("shorter than the track is wide", reply["tuning"]["note"])
        reply, _ = self.call({"pair": answer}, tune_height=26, **ask)
        self.assertRegex(reply["tuning"]["note"], "^In the loops the lines are [34][.][0-9] times their gap apart")
        reply, _ = self.call({"pair": answer}, tune_at=[800, 25], **ask)
        self.assertRegex(reply["tuning"]["note"], "^The loops reach more than 15 mm .* without tune_at")
        reply, _ = self.call({"pair": answer}, **{**ask, "waypoints": [[155, 25]]})
        self.assertRegex(reply["tuning"]["note"], "The tops of the loops .* are 2(.5)? track widths long, as there is no room near mismatch_at for 3")
        # Short steps next to the pads: no room for them all within 15 mm
        way = [[45 * i + 80, 25 + 45 * ((i + 1) // 2)] for i in range(16)] + [[2500, 385]]
        far, _ = self.call({"pair": answer}, **{**ask, "waypoints": way})
        self.assertGreater(far["tuning"]["distance"], 15 / 0.0254)
        self.assertRegex(far["tuning"]["note"], "The loops reach more than 15 mm .* a longer straight part")
        # Where there is room, none of them without tune_height and tune_at
        reply, _ = self.call({"pair": answer}, **ask)
        self.assertNotIn("note", reply["tuning"])
        # Too little for one loop: which height would do
        answer["located"][0] = answer["located"][0].replace(f"pad|{-20 * MIL}|", f"pad|{round(-2.5 * MIL)}|")
        reply, _ = self.call({"pair": answer}, **ask)
        self.assertEqual((reply["tuning"]["loops"], reply["length_difference"]), (0, 2.5))
        self.assertIn("A tune_height under 3.54", reply["tuning"]["note"])
        reply, _ = self.call({"pair": answer}, tune_height=2.5, **ask)
        self.assertEqual(reply["tuning"]["loops"], 2)
        self.assertLessEqual(abs(reply["length_difference"]), 0.1)

    def test_without_match_lengths_nothing_changes(self):
        reply, sent = self.call({"pair": self.pads()}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], dry_run=True)
        self.assertEqual(sorted(sent[0]), ["board_path", "geometry", "layer", "refs"])
        self.assertNotIn("tuning", reply)

    def test_tuning_needs_match_lengths(self):
        for kwargs in ({"tolerance": 5}, {"tune_height": 5}, {"tune_at": [100, 25]}):
            reply, sent = self.call({}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], **kwargs)
            self.assertFalse(reply["success"])
            self.assertIn("match_lengths=True", reply["error"])
            self.assertEqual(sent, [])
        for kwargs in ({"tolerance": -5}, {"tune_height": -5}, {"tune_at": [100]}, {"tune_at": "J1-1"}):
            reply, sent = self.call({}, start=["J1-1", "J1-2"], waypoints=[[400, 25]], match_lengths=True, **kwargs)
            self.assertFalse(reply["success"])
            self.assertEqual(sent, [])

    ASK = {"start": ["J1-1", "J1-2"], "unit": "mm", "width": 0.1, "gap": 0.2, "waypoints": [[25, 0.635]]}
    RULE = {"FLEX": (0.1, 0.12, 0.15, 0.15, 0.2, 0.25), "RIGID": (0.09, 0.1, 0.11, 0.15, 0.2, 0.25)}

    @staticmethod
    def stacks(border, areas=("RIGID|Main", "FLEX|Tail"), rule=RULE, nets=2):
        """Altium's side of 'stacks' for a board whose area changes at x = border mm."""
        def reply(params):
            points = [int(p.split("|")[0]) for p in params["points"].split("~")]
            limits = [f"{stack}|{'|'.join(str(mm(v)) for v in sizes)}|Pair90" if sizes else f"{stack}|unread"
                      for _ in range(nets) for stack, sizes in rule.items()]
            return {"areas": [areas[x > mm(border)] for x in points], "limits": limits}
        return reply

    def changed(self, stacks, changes, **kwargs):
        reply, sent = self.call({"pair": self.pads(), "stacks": stacks}, **{**self.ASK, "dry_run": True, **kwargs},
                                width_changes=changes)
        return reply, sent

    def test_width_change_reply(self):
        reply, sent = self.changed(self.stacks(14), [{"at": [10, 0.635], "width": 0.12}])
        self.assertTrue(reply["success"], reply)
        self.assertEqual([p["geometry"] for p in sent], ["pair", "stacks"])
        self.assertEqual((sent[1]["nets"], sent[1]["layer"]), ("D_P~D_N", "Top Layer"))
        # 5 mm to both sides every 0.05 mm
        points = [[int(v) for v in p.split("|")] for p in sent[1]["points"].split("~")]
        self.assertEqual({y for _, y in points}, {25 * MIL})
        for x, wanted in ((points[0][0], 4.75), (points[-1][0], 15.25)):
            self.assertAlmostEqual(x, mm(wanted), delta=5)
        self.assertLess(max(b[0] - a[0] for a, b in zip(points, points[1:])), mm(0.051))
        self.assertEqual((reply["width"], reply["gap"]), (0.1, 0.2))
        change, = reply["width_changes"]
        self.assertEqual((change["from"], change["to"], change["length"]), ([9.75, 0.635], [10.25, 0.635], 0.5))
        self.assertEqual((change["width"], change["gap"]), ([0.1, 0.12], [0.2, 0.2]))
        self.assertAlmostEqual(change["border_distance"], 3.75, delta=0.026)
        self.assertEqual((change["area_before"], change["area_after"]), ("Main", "Tail"))
        # In the rigid part the rule allows no more than 0.11
        self.assertEqual(len(change["notes"]), 1)
        self.assertIn("The width after it, 0.12, is outside the 0.09 to 0.11 that rule Pair90 allows in Main",
                      change["notes"][0])
        # As place_copper takes them
        for name in "pn":
            tracks = reply[name]["tracks"]
            self.assertEqual({tuple(sorted(t)) for t in tracks}, {("end", "start", "width")})
            self.assertEqual([t["width"] for t in tracks][-12:],
                             [0.1, 0.101, 0.103, 0.105, 0.107, 0.109, 0.111, 0.113, 0.115, 0.117, 0.119, 0.12])
            for a, b in zip(tracks, tracks[1:]):
                self.assertEqual(a["end"], b["start"])

    def test_width_change_sends_every_width(self):
        made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": [], "pairs_checked": 3}
        for kwargs in ({}, {"corner_radius": 1, "waypoints": [[15, 0.635], [15, 10]]}):
            reply, sent = self.call({"pair": self.pads(), "stacks": self.stacks(14), "route": made},
                                    **{**self.ASK, **kwargs},
                                    width_changes=[{"at": [10, 0.635], "width": 0.12}])
            self.assertTrue(reply["success"], reply)
            self.assertEqual([p["geometry"] for p in sent], ["pair", "stacks", "route"])
            self.assertEqual(sent[2]["tracks"], "")
            pieces = [p.split("|") for p in sent[2]["pieces"].split("~")]
            for name, net in (("p", "D_P"), ("n", "D_N")):
                tracks = [p for p in pieces if p[0] == "T" and p[-1] == net]
                self.assertEqual([[round(int(v) / mm(1), 4) for v in p[2:7]] for p in tracks],
                                 [[t["width"], *t["start"], *t["end"]] for t in reply[name]["tracks"]])
                arcs = [p for p in pieces if p[0] == "A" and p[-1] == net]
                self.assertEqual([p[2] for p in arcs], [str(mm(0.1))] * 2 + [str(mm(0.12))] if kwargs else [])

    def test_border_of_the_rigid_part(self):
        def look(stacks):
            reply, _ = self.changed(stacks, [{"at": [10, 0.635], "width": 0.12}])
            self.assertTrue(reply["success"], reply)
            change, = reply["width_changes"]
            return change["border_distance"], change["area_before"], change["area_after"], " ".join(change.get("notes", []))
        open_rule = {"FLEX": (0.05, 0.1, 0.5, 0.05, 0.2, 0.5), "RIGID": (0.05, 0.1, 0.5, 0.05, 0.2, 0.5)}
        distance, before, after, notes = look(self.stacks(14, rule=open_rule))
        self.assertAlmostEqual(distance, 3.75, delta=0.026)
        self.assertEqual(notes, "")
        # On the other side, nearer than 1.27 mm
        distance, before, after, notes = look(self.stacks(8.75, rule=open_rule))
        self.assertAlmostEqual(distance, 1, delta=0.026)
        self.assertEqual((before, after), ("Main", "Tail"))
        self.assertIn("from the border between Main and Tail: keep 1.27 mm (50 mil)", notes)
        self.assertIn("1.27 mm", look(self.stacks(11.45, rule=open_rule))[3])
        self.assertEqual(look(self.stacks(11.57, rule=open_rule))[3], "")
        # In the taper
        distance, _, _, notes = look(self.stacks(10.1, rule=open_rule))
        self.assertEqual(distance, 0)
        self.assertIn("inside this width change", notes)
        # None within 5 mm, and two areas with one stack
        for stacks in (self.stacks(20, rule=open_rule), self.stacks(11, ("RIGID|Main", "RIGID|Other"), open_rule)):
            distance, before, after, notes = look(stacks)
            self.assertEqual((distance, before, after), (None, "Main", "Main"))
            self.assertIn("stays the same for 5 mm", notes)
        # Not read: all, from some point on, or the command itself
        for stacks in (self.stacks(14, ("unread", "unread")), self.stacks(11, ("RIGID|Main", "unread")),
                       self.stacks(11, ("RIGID|Main", "")), {}, None):
            distance, _, _, notes = look(stacks)
            self.assertIsNone(distance)
            self.assertIn("could not be read", notes)

    def test_width_from_the_rule_of_the_stack(self):
        # The pair goes on into the flexible part, or has just left it
        for stacks, width in ((self.stacks(12), 0.12), (self.stacks(8, ("FLEX|Tail", "RIGID|Main")), 0.1)):
            reply, sent = self.changed(stacks, [{"at": [10, 0.635]}], width=0.11)
            self.assertTrue(reply["success"], reply)
            self.assertEqual([p["geometry"] for p in sent], ["pair", "stacks"])
            change, = reply["width_changes"]
            self.assertEqual((change["width"], change["gap"], change["rule"]), ([0.11, width], [0.2, 0.2], "Pair90"))
            self.assertEqual(reply["p"]["tracks"][-1]["width"], width)
        # No such value: not read, no rule, or another one for each line
        def split(params):
            reply = self.stacks(12)(params)
            reply["limits"][2] = reply["limits"][2].replace("Pair90", "Pair100")
            return reply
        for stacks in (self.stacks(12, ("unread", "unread")), self.stacks(12, rule={"FLEX": None, "RIGID": None}),
                       self.stacks(12, rule={}), split, None):
            reply, sent = self.changed(stacks, [{"at": [10, 0.635]}])
            self.assertFalse(reply["success"])
            self.assertIn("Give its width", reply["error"])
            self.assertEqual([p["geometry"] for p in sent], ["pair", "stacks"])
        # The one it has already
        reply, _ = self.changed(self.stacks(20), [{"at": [10, 0.635]}])
        self.assertIn("changes nothing", reply["error"])

    def test_limits_count_up_to_the_next_change(self):
        # 3 mm of flexible part between two changes back and forth, 1.5 mm from it
        def stacks(params):
            reply = self.stacks(0)(params)
            points = [int(p.split("|")[0]) for p in params["points"].split("~")]
            return {**reply, "areas": ["FLEX|Tail" if mm(12) < x < mm(15) else "RIGID|Main" for x in points]}
        rule = {**self.RULE, "RIGID": (0.05, 0.1, 0.5, 0.15, 0.2, 0.25)}
        with mock.patch.dict(self.RULE, rule):
            reply, _ = self.changed(stacks, [{"at": [10.25, 0.635], "width": 0.12},
                                             {"at": [16.75, 0.635], "width": 0.09}])
        self.assertTrue(reply["success"], reply)
        for change in reply["width_changes"]:
            self.assertAlmostEqual(change["border_distance"], 1.5, delta=0.026)
            self.assertNotIn("notes", change)

    def test_width_changes_with_loops_and_gap(self):
        answer = {**self.pads(), "matched": ["", ""]}
        answer["located"][0] = answer["located"][0].replace("pad|0|", f"pad|{-20 * MIL}|")
        reply, _ = self.call({"pair": answer, "stacks": self.stacks(8)}, **self.ASK, match_lengths=True, dry_run=True,
                             width_changes=[{"at": [4, 0.635], "width": 0.12, "gap": 0.18, "length": 1}])
        self.assertTrue(reply["success"], reply)
        self.assertGreater(reply["tuning"]["loops"], 0)
        self.assertLessEqual(abs(reply["length_difference"]), 0.003)
        change, = reply["width_changes"]
        self.assertEqual((change["gap"], change["length"]), ([0.2, 0.18], 1))
        # A place that is not on the pair
        reply, _ = self.changed(self.stacks(14), [{"at": [10, 5], "width": 0.12}])
        self.assertIn("centre line", reply["error"])

    def test_bad_width_changes(self):
        for bad in ("J1-1", [5], [{"width": 0.12}], [{"at": [1]}], [{"at": [1, "x"]}], [{"at": [10, 0.635], "width": -1}],
                    [{"at": [10, 0.635], "widht": 0.12}]):
            reply, sent = self.changed({}, bad)
            self.assertFalse(reply["success"])
            self.assertEqual(sent, [])

    def test_without_width_changes_nothing_changes(self):
        made = {"origin_x": 0, "origin_y": 0, "created": [], "violations": []}
        for given in ({}, {"width_changes": []}):
            reply, sent = self.call({"pair": self.pads(), "route": made}, start=["J1-1", "J1-2"],
                                    waypoints=[[400, 25]], **given)
            self.assertEqual([p["geometry"] for p in sent], ["pair", "route"])
            self.assertNotIn("pieces", sent[1])
            self.assertEqual(reply["p"]["tracks"][1], [11, 50, 30, 31])
            self.assertNotIn("width_changes", reply)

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
