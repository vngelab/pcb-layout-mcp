"""The two tracks of a differential pair, planned as one route.

A pair leaves its two pads as wide as the pads are apart. Where the turn
towards the gap starts depends on the pads. With room for the gap between
them, both lines turn at 45 degrees while still on their pads, early enough
to be at the gap at the pad edge; pads too far apart for that turn at once.
With less room, or with pads closer than the pair's pitch, the lines run
straight to the pad edge and turn there: on the pads they would come too near
the other pad, or the next one. From then on both lines follow one centre
line, half the pair's pitch to either side. The far end is the same, the
other way round.

With a corner radius the corners are arcs. In a corner of the pair both lines
turn about the same point, half the pitch inside and outside the radius, so
the gap is the same all the way round. The corners a line has on its own at
the pads get the largest radius that fits, up to the one asked for.

The shorter line can be made as long as the other with loops: trapezoids with
sides at 45 degrees to the line, on the side away from the other line, next to
the place where the lengths part. They take the place of straight tracks once
the route is planned, so a route is the same with and without them.

The width and the gap can change along the way, as where a pair goes from the
rigid part of a board to a flexible one. They change over a short taper on a
straight part, in steps, both lines at the same place; the centre line stays
where it is. Corners, loops and the end pads take the width and the gap the
pair has there.

Everything is in Altium's internal units (10000 per mil) from the board
origin. Every segment is exactly 0, 45 or 90 degrees: a line is kept as an
integer point and one of eight directions, and corners are where two such
lines cross, never a position rounded on its own. Only the pieces of a taper
are at an angle of their own, a fraction of a degree. An arc's centre and
radius are whole units too, so its ends can be up to two units off the
segments.
"""
import itertools
import math
from typing import Callable, Dict, List, Optional, Tuple

Point = Tuple[int, int]

# Counter-clockwise from +x, 45 degrees apart
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
EXITS = {"right": 0, "up": 2, "left": 4, "down": 6}
# Cost of a turn of 0, 45 or 90 degrees; sharper ones are not routed
TURN_COST = {0: 0, 1: 1, 2: 4}
# An arc starts this many radii before a corner of 45, 90 or 135 degrees
TANGENT = {1: math.tan(math.pi / 8), 2: 1.0, 3: math.tan(3 * math.pi / 8)}
# A right angle is cut this many pair pitches from the corner by default
CHAMFER_PITCHES = 3
# A waypoint (or the axis of the end pads) this close to a straight line from
# the point before it is meant to be on it: 1 mil. Coordinates arrive rounded,
# and a jog that small leaves no room for the pair's corners
ALIGN = 10000


# Rounding to whole units moves the end of an arc by up to this much
SNAP = 2
# The top of a loop, and the line between two of them, is this many widths
# long: the first where there is room, then the next ones
LOOP_TOPS = (3, 2.5, 2)
# From centre to centre a loop stays this many widths away from the rest of
# the pair: 4 widths of space
LOOP_CLEAR = 5
# How many times the pair's usual gap apart the two lines should be in a loop
# at most, and how many where there is no room for loops that low
LOOP_GAP = 2
LOOP_WIDEST_GAP = 3
# A loop's side is at least this many widths long where that keeps to LOOP_GAP.
# Where the gap is narrow it is shorter, but not under one width
LOOP_SIDE = 1.5
# Loops lie within 15 mm of line from where the lengths part if there is room
LOOP_REACH = 5905511
# Loops may be this much higher than asked for when that saves one
HEIGHT_SLACK = 1.01
# Lines this close in length (0.1 mil) are equal
EQUAL = 1000
# Loops are added until the lengths differ by this part of the tolerance
TOLERANCE_KEPT = 0.9
# The lines are coupled where they are at their gap, give or take this much
# (0.1 mil: arcs are measured as chords), looked at in steps of 0.5 mil
COUPLED = 1000
COUPLED_STEP = 5000
# A change of width is made in this many steps
TAPER_STEPS = 10
# The layer stack is looked at up to 5 mm to either side of a change of
# width, every 0.05 mm
STACK_REACH = 1968504
STACK_STEP = 19685


class PairError(ValueError):
    pass


class NoRoomError(PairError):
    """A corner does not fit where the waypoints put it."""


def _cross(a: Point, b: Point) -> int:
    return a[0] * b[1] - a[1] * b[0]


def _dot(a: Point, b: Point) -> int:
    return a[0] * b[0] + a[1] * b[1]


def _sub(a: Point, b: Point) -> Point:
    return a[0] - b[0], a[1] - b[1]


def _step(p: Point, d: int, n: int) -> Point:
    return p[0] + DIRS[d][0] * n, p[1] + DIRS[d][1] * n


def _turn(a: int, b: int) -> int:
    """Turn between two directions in steps of 45 degrees, 0 to 4."""
    t = (b - a) % 8
    return min(t, 8 - t)


def _direction(a: Point, b: Point) -> Optional[int]:
    """The direction from a to b, None when it is not one of the eight."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if (dx or dy) and (not dx or not dy or abs(dx) == abs(dy)):
        return DIRS.index(((dx > 0) - (dx < 0), (dy > 0) - (dy < 0)))
    return None


def _steps(length: float, d: int) -> int:
    """Whole steps in direction d that are at least length long."""
    return math.ceil(length / math.hypot(*DIRS[d]) - 1e-9)


def _meet(p: Point, dp: int, q: Point, dq: int) -> Point:
    """Where the line through p in direction dp crosses the one through q."""
    num, den = _cross(_sub(q, p), DIRS[dq]), _cross(DIRS[dp], DIRS[dq])
    t = num / den if num % den else num // den
    return round(p[0] + DIRS[dp][0] * t), round(p[1] + DIRS[dp][1] * t)


def pad_reach(x_size: int, y_size: int, rotation: float, d: int) -> int:
    """From the centre of a pad to its edge in direction d. The pad counts
    as a rectangle: a rounded end reaches no further."""
    a = math.atan2(DIRS[d][1], DIRS[d][0]) - math.radians(rotation)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    reach = [half / v for half, v in ((x_size / 2, c), (y_size / 2, s)) if v > 1e-6]
    return round(min(reach))


def exit_direction(p: Point, n: Point, towards: Point, wanted: str = "") -> int:
    """The direction a pair leaves its two pads in: square to the line
    through them, on the side of `towards`, or the one asked for."""
    if wanted:
        if wanted not in EXITS:
            raise PairError(f"an exit is one of {', '.join(EXITS)}, not '{wanted}'")
        return EXITS[wanted]
    d = _sub(n, p)
    size = math.hypot(*d)
    if not size:
        raise PairError("both lines start at the same point")
    mid = ((p[0] + n[0]) / 2, (p[1] + n[1]) / 2)
    ahead = (towards[0] - mid[0], towards[1] - mid[1])
    best = max(range(8), key=lambda i: round(abs(_cross(DIRS[i], d)) / math.hypot(*DIRS[i]) / size, 6) * 4
               + (1 if _dot(DIRS[i], ahead) > 0 else 0))
    if _dot(DIRS[best], ahead) <= 0:
        raise PairError("the route does not leave the pads to one side: give the exit (left, right, up or down)")
    return best


def _onto(p: Point, q: Point, d: int) -> Point:
    """p moved onto the line through q in direction d."""
    ux, uy = DIRS[d]
    if not uy:
        return p[0], q[1]
    return q[0] + ux * uy * (p[1] - q[1]), p[1]


def _aligned(p: Point, q: Point) -> Point:
    """p, moved onto a line of 0, 45 or 90 degrees through q when it is
    within ALIGN of one."""
    near = min((_onto(p, q, d) for d in range(4)), key=lambda c: math.dist(c, p))
    return near if math.dist(near, p) <= ALIGN and near != q else p


class _Fan:
    """The pair between its two pads and the point where it is at its gap.

    axis: a point the centre line passes through, when it is not to be
    exactly half way between the pads."""

    def __init__(self, p: Point, n: Point, p_pad: tuple, n_pad: tuple, d: int, width: int, gap: int,
                 axis: Optional[Point] = None, radius: int = 0):
        self.d = d
        u = DIRS[d]
        pitch = width + gap
        self.mid = ((p[0] + n[0]) // 2, (p[1] + n[1]) // 2)
        if axis:
            self.mid = _onto(self.mid, axis, d)
        # Twice the lateral distance to the axis, positive to the left of d
        side = _cross(u, _sub(p, n))
        if not side:
            raise PairError("the pads are one behind the other in the direction the pair leaves them: "
                            "give another exit (left, right, up or down)")
        self.p_left = side > 0
        apart = abs(side) / math.hypot(*u)
        # Both lines turn at the same height: at the edge of the pad reaching
        # further, or before it so that they are at the gap there
        height = max(_dot(u, p) + _dot(u, u) * _steps(pad_reach(*p_pad, d), d),
                     _dot(u, n) + _dot(u, u) * _steps(pad_reach(*n_pad, d), d))
        across = (d + 2) % 8
        on_pad = apart > pitch and apart - pad_reach(*p_pad, across) - pad_reach(*n_pad, across) >= gap
        if on_pad:
            height = max(height - _dot(u, u) * _steps((apart - pitch) / 2, d), _dot(u, p), _dot(u, n))
        self.lines = self._turned_at(height, p, n, pitch)
        # How far before its first corner a line may leave the straight
        self.lead_in = math.inf
        if radius and not on_pad:
            # Straight to the pad edge: the arc starts there, its corner lies further on
            slant_length = max(math.dist(line[1], line[3]) for line in self.lines)
            steps = _steps(min(radius * TANGENT[1], slant_length / 2), d)
            self.lead_in = steps * math.hypot(*u)
            self.lines = self._turned_at(height + _dot(u, u) * steps, p, n, pitch)
        top = max(_dot(u, line[3]) for line in self.lines)
        self.centre = _step(self.mid, d, -(-(top - _dot(u, self.mid)) // _dot(u, u)))
        self.slant_length = round(max(math.dist(line[1], line[3]) for line in self.lines))
        # Straight after the centre that the lines' last corner needs for the smallest arc
        self.lead_out = width / 2 * TANGENT[1] + SNAP if radius and self.slant_length else 0

    def _turned_at(self, height: int, p: Point, n: Point, pitch: int) -> List[Tuple[Point, Point, int, Point]]:
        """(pad, first corner, direction from there, second corner) of both
        lines when they turn at this height."""
        d, u, lines = self.d, DIRS[self.d], []
        for start, left in ((p, self.p_left), (n, not self.p_left)):
            edge = _step(start, d, -(-(height - _dot(u, start)) // _dot(u, u)))
            beside = _offset(self.mid, d, left, pitch)
            slant = (d + (1 if _cross(u, _sub(beside, edge)) > 0 else -1)) % 8
            lines.append((start, edge, slant, _meet(edge, slant, beside, d)))
        return lines


def _offset(q: Point, d: int, left: bool, pitch: int) -> Point:
    """A point on the line half the pitch beside the one through q."""
    side = (d + (2 if left else -2)) % 8
    return _step(q, side, _steps(pitch / 2, d))


def _legs(a: Point, b: Point) -> List[List[Point]]:
    """The ways from a to b in at most two segments of 0, 45 or 90 degrees."""
    if _direction(a, b) is not None:
        return [[b]]
    dx, dy = b[0] - a[0], b[1] - a[1]
    m = min(abs(dx), abs(dy))
    diag = (m if dx > 0 else -m, m if dy > 0 else -m)
    return [[_sub(b, diag), b], [(a[0] + diag[0], a[1] + diag[1]), b]]


def _centre_line(points: List[Point], first: int, last: Optional[int], radius: int = 0,
                 keep: Tuple[float, float] = (0, 0)) -> List[Point]:
    """The corners of the centre line through the points with the least
    turning, leaving in direction first and arriving in direction last. With
    radius, only ways with room for an arc of that radius in every corner,
    and keep left straight at the start and at the end."""
    points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    # By the direction the line arrives in and, with radius, its last corner
    # and what the arc there takes of the line after it
    states: Dict[tuple, Tuple[float, List[Point]]] = {(first, points[0], keep[0]): (0, [points[0]])}
    for i, b in enumerate(points[1:]):
        after: Dict[tuple, Tuple[float, List[Point]]] = {}
        for (d, bend, taken), (cost, path) in states.items():
            for legs in _legs(points[i], b):
                total, at, here, corner, used = cost, d, points[i], bend, taken
                for q in legs:
                    to = _direction(here, q)
                    turn = _turn(at, to)
                    total += TURN_COST.get(turn, math.inf)
                    if radius and turn in TANGENT:
                        needs = radius * TANGENT[turn]
                        if used + needs > math.dist(corner, here) + SNAP:
                            total = math.inf
                        corner, used = here, needs
                    at, here = to, q
                key = (at, corner, used)
                if total < after.get(key, (math.inf,))[0]:
                    after[key] = (total, path + legs)
        if not after:
            raise PairError(f"waypoint {i + 1 if i < len(points) - 2 else 'at the end'}: the pair would have to turn "
                            "back on itself to reach it. Waypoints lie ahead of the pads, in the direction the "
                            "pair leaves them")
        states = after
    ends = [(cost + (TURN_COST.get(_turn(d, last), math.inf) if last is not None else 0), path)
            for (d, bend, taken), (cost, path) in states.items()
            if taken + keep[1] <= math.dist(bend, points[-1]) + SNAP]
    if not ends:
        raise NoRoomError(_no_room(points[-1], "corner_radius"))
    cost, path = min(ends, key=lambda e: e[0])
    if cost == math.inf:
        raise PairError("the pair would have to turn back on itself to reach the end pads: add a waypoint in "
                        "front of them")
    return path


def _cross_over(s: Tuple[int, int, int, int], t: Tuple[int, int, int, int]) -> bool:
    def side(a, b, p):
        v = _cross(_sub(b, a), _sub(p, a))
        return (v > 0) - (v < 0)
    a, b, c, d = s[:2], s[2:], t[:2], t[2:]
    return side(a, b, c) != side(a, b, d) and side(c, d, a) != side(c, d, b)


def _merge(path: List[Point]) -> List[Point]:
    out: List[Point] = []
    for p in path:
        if out and p == out[-1]:
            continue
        if len(out) > 1 and _direction(out[-2], out[-1]) == _direction(out[-1], p):
            out[-1] = p
        else:
            out.append(p)
    return out


def _cut_corners(path: List[Point], chamfers: List[int]) -> List[Point]:
    """The path with every right angle cut at 45 degrees, chamfers for each
    corner in it."""
    out = [path[0]]
    for a, b, c, chamfer in zip(path, path[1:], path[2:], chamfers):
        d1, d2 = _direction(a, b), _direction(b, c)
        if _turn(d1, d2) == 2:
            shorter = min(max(abs(v) for v in _sub(b, a)), max(abs(v) for v in _sub(c, b)))
            n = min(_steps(chamfer, d1), shorter // 2)
            out += [_step(b, d1, -n), _step(b, d2, n)]
        else:
            out.append(b)
    return _merge(out + [path[-1]])


def _round_corner(corner: Point, d1: int, d2: int, radius: float, lines: List[Tuple[Point, int]],
                  width: int) -> List[dict]:
    """Arcs about one centre for the corner of a path from direction d1 to d2.

    lines has (the line's own corner, its radius) for each line taking part;
    radius is that of the path. The whole-number centre is the one where the
    arcs' ends meet the straight parts best."""
    side = 2 if _cross(DIRS[d1], DIRS[d2]) > 0 else -2

    def unit(d):
        size = math.hypot(*DIRS[d % 8])
        return DIRS[d % 8][0] / size, DIRS[d % 8][1] / size

    ahead, in1, in2 = unit(d1), unit(d1 + side), unit(d2 + side)
    tangent = radius * TANGENT[_turn(d1, d2)]
    near = [round(corner[i] - ahead[i] * tangent + in1[i] * radius) for i in (0, 1)]

    def touch(centre, vertex, d):
        """The point of the straight part next to the centre."""
        return _step(vertex, d, round(_dot(_sub(centre, vertex), DIRS[d]) / _dot(DIRS[d], DIRS[d])))

    def off(centre):
        return max(math.dist(touch(centre, vertex, d), (centre[0] - inward[0] * r, centre[1] - inward[1] * r))
                   for vertex, r in lines for d, inward in ((d1, in1), (d2, in2)))

    centre = min(((near[0] + i, near[1] + j) for i in (0, -1, 1) for j in (0, -1, 1)), key=off)
    angles = [(d1 - side) % 8 * 45, (d2 - side) % 8 * 45]
    if side < 0:
        angles.reverse()
    return [{"kind": "arc", "width": width, "from": touch(centre, vertex, d1), "to": touch(centre, vertex, d2),
             "center": centre, "radius": r, "start_angle": angles[0], "end_angle": angles[1]} for vertex, r in lines]


def _line_pieces(path: List[tuple], width: int) -> List[dict]:
    """The pieces of one line, in order, along path: (corner, direction the
    line goes on in from it, how it is rounded). The last is None for a sharp
    corner, an arc of _round_corner, or for a corner of this line alone the
    most its arc may take of the straight parts on either side."""
    legs: List[list] = []
    for (a, d, _), (b, _, bend) in zip(path, path[1:]):
        if a == b:
            continue
        if legs and legs[-1][2] == d:
            legs[-1][1], legs[-1][3] = b, bend
        else:
            legs.append([a, b, d, bend])
    bends = [leg[3] for leg in legs[:-1]]
    turns = [_turn(leg[2], after[2]) for leg, after in zip(legs, legs[1:])]
    fixed = [isinstance(bend, dict) for bend in bends]
    # What each corner takes of the legs that meet in it
    taken = [bend["radius"] * TANGENT[turn] if is_arc else bend or 0
             for bend, turn, is_arc in zip(bends, turns, fixed)]
    inner = range(len(bends))
    for i, (a, b, _, _) in enumerate(legs):
        ends = [j for j in (i - 1, i) if j in inner]
        room = math.dist(a, b) - sum(taken[j] for j in ends if fixed[j])
        own = [j for j in ends if not fixed[j]]
        if len(own) == 1:
            taken[own[0]] = max(0, min(taken[own[0]], room))
    for i, (a, b, _, _) in enumerate(legs[1:-1], 1):
        if not fixed[i - 1] and not fixed[i]:
            taken[i - 1], taken[i] = _share(taken[i - 1], taken[i], math.dist(a, b))
    pieces = []
    at = path[0][0]
    for i, (_, b, d, bend) in enumerate(legs):
        arc = None
        if i in inner and fixed[i]:
            arc = bend
        elif i in inner and bend:
            r = math.floor(taken[i] / TANGENT[turns[i]])
            # Under half the width the inside of the corner stays sharp
            if 2 * r >= width:
                arc = {**_round_corner(b, d, legs[i + 1][2], r, [(b, r)], width)[0], "corner": b}
        to = arc["from"] if arc else b
        between_arcs = arc and pieces and pieces[-1]["kind"] == "arc"
        if _dot(_sub(to, at), DIRS[d]) > 0 and not (between_arcs and math.dist(at, to) <= SNAP):
            pieces.append({"kind": "track", "width": width, "from": at, "to": to})
            at = to
        if arc:
            pieces.append({**arc, "from": at})
            at = arc["to"]
        elif pieces:
            # An arc that takes all of the last leg ends on the pad
            pieces[-1]["to"] = at = to
    return pieces


def round_path(points: List[Point], radius: int, width: int, keep: tuple = ()) -> Tuple[List[dict], List[dict]]:
    """The pieces of a single line through the points, its corners arcs of
    this radius, and the corners that did not get it: [{"at", "radius"}],
    radius 0 for one left sharp.

    Every segment between the points is 0, 45 or 90 degrees. Where a segment
    is too short an arc gets the largest radius that fits, down to half the
    width. The line keeps going through the points in keep, so a corner there
    stays sharp, as does a turn straight back."""
    path = _merge(points)
    ways = [_direction(a, b) for a, b in zip(path, path[1:])]
    bends = [None]
    for corner, d1, d2 in zip(path[1:], ways, ways[1:]):
        turn = _turn(d1, d2)
        bends.append(radius * TANGENT[turn] if turn in TANGENT and corner not in keep else None)
    pieces = _line_pieces(list(zip(path, ways + [None], bends + [None])), width)
    radii = {piece["corner"]: piece["radius"] for piece in pieces if piece["kind"] == "arc"}
    return pieces, [{"at": corner, "radius": radii.get(corner, 0)} for corner in path[1:-1]
                    if radii.get(corner, 0) < radius - SNAP]


def _share(a: float, b: float, room: float) -> Tuple[float, float]:
    """a and b, cut down to fit into room together."""
    if a + b <= room:
        return a, b
    a = max(min(a, room / 2), room - b)
    return a, room - a


def _no_room(p: Point, setting: str) -> str:
    return (f"not enough room for the pair to turn near {p[0] / 10000:g}, {p[1] / 10000:g} mil: "
            f"move the waypoints further apart or further from the pads, or set a smaller {setting}")


def piece_length(piece: dict) -> float:
    if piece["kind"] == "arc":
        return piece["radius"] * math.radians((piece["end_angle"] - piece["start_angle"]) % 360)
    return math.dist(piece["from"], piece["to"])


def _length(pieces: List[dict]) -> float:
    return sum(piece_length(piece) for piece in pieces)


def _chords(piece: dict, step: int = 15) -> List[Tuple[int, int, int, int]]:
    """The piece as straight segments, an arc as one for every step degrees."""
    if piece["kind"] == "track":
        return [piece["from"] + piece["to"]]
    (x, y), r = piece["center"], piece["radius"]
    first, sweep = piece["start_angle"], (piece["end_angle"] - piece["start_angle"]) % 360
    angles = [math.radians(first + a) for a in range(0, sweep + 1, step)]
    points = [(round(x + r * math.cos(a)), round(y + r * math.sin(a))) for a in angles]
    return [a + b for a, b in zip(points, points[1:])]


def _apart(s: Tuple[int, int, int, int], t: Tuple[int, int, int, int]) -> float:
    """The least distance between two segments."""
    if _cross_over(s, t):
        return 0
    a, b, c, d = s[:2], s[2:], t[:2], t[2:]
    return min(_from_line(a, c, d), _from_line(b, c, d), _from_line(c, a, b), _from_line(d, a, b))


def _from_line(p: Point, a: Point, b: Point) -> float:
    """The distance from a point to the segment from a to b."""
    d = _sub(b, a)
    k = max(0, min(1, _dot(_sub(p, a), d) / (_dot(d, d) or 1)))
    return math.dist(p, (a[0] + k * d[0], a[1] + k * d[1]))


class _Loop:
    """The shape of a loop of this height on a line of this width: a
    trapezoid with a top of so many widths, its corners rounded up to
    radius."""

    def __init__(self, height: float, width: int, radius: float, top: float = LOOP_TOPS[0]):
        self.height = height
        # The arcs at both ends of a side share it, and those at both ends of the top
        self.radius = min(radius, height * math.sqrt(2) / 2 / TANGENT[1], _widest_arc(width, top))
        if 2 * self.radius < width:
            self.radius = 0
        self.bend = self.radius * TANGENT[1]
        # What one loop adds to the line
        self.gain = 2 * height * (math.sqrt(2) - 1) - 4 * self.radius * (2 * TANGENT[1] - math.pi / 4)
        # Kept to all other parts of the pair. An arc passes its corner on the
        # inside, which brings it nearer to them; 0.01 mil for rounding
        self.near = LOOP_CLEAR * width + self.radius * (1 / math.cos(math.pi / 8) - 1) + 100
        self.top = top * width

    def steps(self, d: int) -> Tuple[int, int, int]:
        """(side, top, whole length along the line) on a line in direction
        d, in steps of the direction each of them runs in."""
        side, top = round(self.height * math.hypot(*DIRS[d])), _steps(self.top, d)
        # The two sides of a loop on a diagonal are one step in x and one in y
        return side, top, top + (side if d % 2 else 2 * side)


def _widest_arc(width: int, top: float) -> float:
    """The largest radius that has room on the top of a loop."""
    return top * width / 2 / TANGENT[1]


def _loop_adding(gain: float, width: int, radius: float, top: float = LOOP_TOPS[0]) -> _Loop:
    """The loop that adds this much."""
    radius = min(radius, _widest_arc(width, top))
    sharp = 2 * (math.sqrt(2) - 1)
    loop = _Loop(gain / sharp, width, radius, top)
    if loop.radius:
        saved = 4 * (2 * TANGENT[1] - math.pi / 4)
        height = gain / (sharp - saved * math.sqrt(2) / 2 / TANGENT[1])
        if height * math.sqrt(2) / 2 / TANGENT[1] > radius:
            height = (gain + saved * radius) / sharp
        loop = _Loop(height, width, radius, top)
    return loop


class _Tuning:
    """Loops on one line of a planned pair.

    pieces and beside are the line's and the other line's; runs the straight
    parts of the pair, (from, to, direction, whether loops may lie there) of
    the centre line; left whether the line is left of the centre line; sizes
    the (width, pitch) of the pair on each run."""

    def __init__(self, pieces: List[dict], beside: List[dict], runs: List[tuple], left: bool,
                 sizes: List[Tuple[int, int]]):
        self.pieces, self.beside, self.runs = pieces, beside, runs
        self.sizes = [(width, pitch - width) for width, pitch in sizes]
        self.side = 1 if left else -1
        self.on = self._on_runs(pieces, left, sizes)
        self.on_beside = self._on_runs(beside, not left, sizes)
        # Where each piece starts, along the line
        self.start = [0.0]
        for piece in pieces:
            self.start.append(self.start[-1] + piece_length(piece))
        self.length = self.start[-1]
        # Every segment next to the line's loops, with how far an arc bulges out of it
        self.own_copper = [self._copper(piece) for piece in pieces]
        self.beside_copper = [self._copper(piece) for piece in beside]

    def _on_runs(self, pieces: List[dict], left: bool, sizes: List[Tuple[int, int]]) -> List[List[int]]:
        """For each run the indexes of the line's tracks on it."""
        found, at = [], 0
        for (a, b, d, _), (_, pitch) in zip(self.runs, sizes):
            u, q = DIRS[d], _offset(a, d, left, pitch)
            on = [i for i in range(at, len(pieces)) if pieces[i]["kind"] == "track"
                  and _direction(pieces[i]["from"], pieces[i]["to"]) == d and not _cross(u, _sub(pieces[i]["from"], q))
                  and _dot(u, pieces[i]["from"]) < _dot(u, b) and _dot(u, pieces[i]["to"]) > _dot(u, a)]
            at = on[-1] + 1 if on else at
            found.append(on)
        return found

    @staticmethod
    def _copper(piece: dict) -> List[Tuple[tuple, float, int]]:
        bulge = piece["radius"] * (1 - math.cos(math.radians(2.5))) + 1 if piece["kind"] == "arc" else 0
        return [(chord, bulge, piece["width"]) for chord in _chords(piece, 5)]

    def mismatch(self) -> Tuple[float, float]:
        """Between which two points along the line it loses the most length
        to the other line: at the pads, or in one of the corners. Both lines
        are cut square to the pair in the middle of every straight part, and
        the pieces between two cuts compared."""
        starts = [0.0]
        for piece in self.beside:
            starts.append(starts[-1] + piece_length(piece))
        # (what the line is behind at the cut, where the straight part starts and ends)
        cuts = [(0.0, 0.0, 0.0)]
        for (_, _, d, straight), own, other in zip(self.runs, self.on, self.on_beside):
            if not straight or not own or not other:
                continue
            ends = [[_dot(DIRS[d], p) for p in (pieces[on[0]]["from"], pieces[on[-1]]["to"])]
                    for pieces, on in ((self.pieces, own), (self.beside, other))]
            if min(e[1] for e in ends) <= max(e[0] for e in ends):
                continue
            # The cut itself adds as much to both
            behind = starts[other[0]] - self.start[own[0]] + (ends[0][0] - ends[1][0]) / math.hypot(*DIRS[d])
            cuts.append((behind, self.start[own[0]], self.start[own[-1] + 1]))
        cuts.append((starts[-1] - self.length, self.length, self.length))
        before, after = max(zip(cuts, cuts[1:]), key=lambda part: round(part[1][0] - part[0][0], 3))
        return before[2], after[1]

    def point(self, at: float) -> Point:
        """The point at this length along the line."""
        i = next((i for i, end in enumerate(self.start[1:]) if at <= end), len(self.pieces) - 1)
        piece = self.pieces[i]
        if piece["kind"] == "arc":
            points = [chord[:2] for chord in _chords(piece, 5)] + [_chords(piece, 5)[-1][2:]]
            if math.dist(points[0], piece["from"]) > math.dist(points[-1], piece["from"]):
                points.reverse()
            return points[round((at - self.start[i]) / piece_length(piece) * (len(points) - 1))]
        part = (at - self.start[i]) / (piece_length(piece) or 1)
        return tuple(round(a + part * (b - a)) for a, b in zip(piece["from"], piece["to"]))

    def straights(self) -> List[dict]:
        """The tracks loops may lie on: of the width the pair has there, clear
        of the pads. free is the part between the pads, in steps from the
        start."""
        found = []
        for i, ((a, b, d, straight), on) in enumerate(zip(self.runs, self.on)):
            u = DIRS[d]
            for index in on if straight else ():
                piece = self.pieces[index]
                if piece["width"] != self.sizes[i][0]:
                    continue
                low, high = 0, _dot(u, _sub(piece["to"], piece["from"])) // _dot(u, u)
                if i == 0:
                    low = max(low, -(-_dot(u, _sub(a, piece["from"])) // _dot(u, u)))
                if i == len(self.runs) - 1:
                    high = min(high, _dot(u, _sub(b, piece["from"])) // _dot(u, u))
                if low < high:
                    found.append({"index": index, "run": i, "d": d, "from": piece["from"], "free": (low, high)})
        return found

    def corners(self, straight: dict, at: int, loop: _Loop) -> List[Point]:
        """The four corners of a loop that starts at steps along a straight."""
        d = straight["d"]
        side, top, _ = loop.steps(d)
        a = _step(straight["from"], d, at)
        b = _step(a, (d + self.side) % 8, side)
        c = _step(b, d, top)
        return [a, b, c, _step(c, (d - self.side) % 8, side)]

    def _segments(self, straight: dict, at: int, loop: _Loop) -> List[Tuple[int, int, int, int]]:
        corners = self.corners(straight, at, loop)
        return [p + q for p, q in zip(corners, corners[1:])]

    def width(self, straight: dict) -> int:
        """The line's width on one of the straights."""
        return self.sizes[straight["run"]][0]

    def size(self, straight: dict) -> Tuple[int, int]:
        """The line's width and the pair's gap on one of the straights."""
        return self.sizes[straight["run"]]

    def nearest_sizes(self, place: Tuple[float, float]) -> List[Tuple[int, int]]:
        """The widths and gaps of the straights, those nearest to a place
        along the line first."""
        away = []
        for straight in self.straights():
            start, size = self.start[straight["index"]], math.hypot(*DIRS[straight["d"]])
            low, high = (start + steps * size for steps in straight["free"])
            away.append((max(low - place[1], place[0] - high, 0), self.size(straight)))
        return list(dict.fromkeys(size for _, size in sorted(away))) or self.sizes[:1]

    def _around(self, straight: dict, laid: List[tuple]) -> List[Tuple[tuple, float]]:
        """All copper of the pair but the straight itself and the other line
        beside it."""
        beside = self.on_beside[straight["run"]]
        copper = [c for i, piece in enumerate(self.own_copper) if i != straight["index"] for c in piece]
        copper += [c for i, piece in enumerate(self.beside_copper) if i not in beside for c in piece]
        copper += [(segment, 0, self.width(other)) for other, at, loop in laid if other is not straight
                   for segment in self._segments(other, at, loop)]
        # From centre to centre, wider copper has to be further away
        return [(segment, bulge + max(0, width - self.width(straight)) / 2) for segment, bulge, width in copper]

    def _short_of(self, straight: dict, at: int, loop: _Loop, around: List[Tuple[tuple, float]]) -> float:
        """How much too near to the rest of the pair a loop would come."""
        worst = 0.0
        segments = self._segments(straight, at, loop)
        x1, x2 = (f(s[i] for s in segments for i in (0, 2)) for f in (min, max))
        y1, y2 = (f(s[i] for s in segments for i in (1, 3)) for f in (min, max))
        for other, bulge in around:
            need = loop.near + bulge
            if (min(other[0], other[2]) - x2 >= need or x1 - max(other[0], other[2]) >= need
                    or min(other[1], other[3]) - y2 >= need or y1 - max(other[1], other[3]) >= need):
                continue
            worst = max(worst, need - min(_apart(segment, other) for segment in segments))
        return worst

    def lay(self, shape: Callable[[Tuple[int, int]], Optional[_Loop]], count: int,
            place: Tuple[float, float], reach: float) -> List[Tuple[dict, int, _Loop]]:
        """Up to count loops as near as possible to a place along the line,
        within reach of it, as (straight, steps along it, loop). shape
        gives the loop for a (width, gap), None for no loops there."""
        options = []
        for straight in self.straights():
            start, size = self.start[straight["index"]], math.hypot(*DIRS[straight["d"]])
            low, high = straight["free"]
            if start >= place[1]:
                away = start + low * size - place[1]
                high = math.floor(min((place[1] + reach - start) / size, high))
            elif self.start[straight["index"] + 1] <= place[0]:
                away = place[0] - start - high * size
                low = math.ceil(max((place[0] - reach - start) / size, low))
            else:
                continue
            if low < high:
                options.append((away, (low - high) * size, start >= place[1], straight, low, high))
        laid: List[Tuple[dict, int, _Loop]] = []
        # The nearest first, of two next to the same corner the longer one
        for _, _, forward, straight, low, high in sorted(options, key=lambda option: option[:2]):
            loop = shape(self.size(straight))
            if not loop:
                continue
            d, length = straight["d"], loop.steps(straight["d"])[2]
            between = _steps(loop.top, d)
            low, high = max(low, straight["free"][0] + between), min(high, straight["free"][1] - between) - length
            around = self._around(straight, laid)
            at = low if forward else high
            while len(laid) < count and low <= at <= high:
                short = self._short_of(straight, at, loop, around)
                if short:
                    move = _steps(max(short, self.width(straight) / 20), d)
                else:
                    laid.append((straight, at, loop))
                    move = length + between
                at += move if forward else -move
        return laid

    def lay_at(self, shape: Callable[[Tuple[int, int]], Optional[_Loop]], count: int,
               point: Point) -> List[Tuple[dict, int, _Loop]]:
        """Up to count loops in a row on the straight nearest to a point, as
        near to it as possible."""
        def onto(straight):
            """Steps along the straight to its point next to the given one."""
            u = DIRS[straight["d"]]
            at = _dot(u, _sub(point, straight["from"])) / _dot(u, u)
            return max(straight["free"][0], min(straight["free"][1], round(at)))

        straights = self.straights()
        if not straights:
            return []
        straight = min(straights, key=lambda s: math.dist(point, _step(s["from"], s["d"], onto(s))))
        loop = shape(self.size(straight))
        if not loop:
            return []
        d, length = straight["d"], loop.steps(straight["d"])[2]
        between = _steps(loop.top, d)
        low, high = straight["free"][0] + between, straight["free"][1] - between
        around = self._around(straight, [])
        for n in range(min(count, (high - low + between) // (length + between)), 0, -1):
            last = high - n * length - (n - 1) * between
            middle = max(low, min(last, onto(straight) - (last - high) // -2))
            found = []
            for way in (1, -1):
                at = middle
                while low <= at <= last:
                    row = [(straight, at + i * (length + between), loop) for i in range(n)]
                    short = max(self._short_of(*one, around) for one in row)
                    if not short:
                        found.append((abs(at - middle), row))
                        break
                    at += way * _steps(max(short, self.width(straight) / 20), d)
            if found:
                return min(found, key=lambda f: f[0])[1]
        return []

    def with_loops(self, laid: List[Tuple[dict, int, _Loop]]) -> List[dict]:
        """The line's pieces with these loops in it."""
        pieces = list(self.pieces)
        for index in sorted({straight["index"] for straight, _, _ in laid}, reverse=True):
            row = sorted((one for one in laid if one[0]["index"] == index), key=lambda one: one[1])
            d, piece = row[0][0]["d"], self.pieces[index]
            path = [(piece["from"], d, None)]
            for straight, at, loop in row:
                ways = ((d + self.side) % 8, d, (d - self.side) % 8, d)
                path += [(p, way, loop.bend or None) for p, way in zip(self.corners(straight, at, loop), ways)]
            pieces[index:index + 1] = _line_pieces(path + [(piece["to"], None, None)], piece["width"])
        return pieces


def _match_lengths(plan: dict, runs: List[tuple], p_left: bool, width: int, pitch: int, radius: int,
                   tolerance: int = 0, height: int = 0, at: Optional[Point] = None,
                   sizes: Optional[List[Tuple[int, int]]] = None) -> None:
    """Loops for the shorter line of a plan until its length is within the
    tolerance of the other's, or without one until it is as long, and what
    was done as plan["tuning"]. sizes has the (width, pitch) of each
    run where they are not all the same."""
    lengths = {name: _length(plan[f"{name}_pieces"]) for name in "pn"}
    name, other = sorted("pn", key=lengths.get)
    missing = lengths[other] - lengths[name]
    tuning = plan["tuning"] = {"loops": 0, "line": name, "difference_before": plan["p_length"] - plan["n_length"]}
    if missing <= max(tolerance, EQUAL):
        tuning["reason"] = "tolerance" if missing > EQUAL else "equal"
        return

    line = _Tuning(plan[f"{name}_pieces"], plan[f"{other}_pieces"], runs, (name == "p") == p_left,
                   sizes or [(width, pitch)] * len(runs))
    place = line.mismatch()

    def lowest(size):
        """The height that gives the shortest side."""
        return min(size[0] / math.sqrt(2), highest(size))

    def highest(size):
        return height or (LOOP_WIDEST_GAP - 1) * size[1]

    def fewest(size, top):
        return math.ceil(missing / _Loop(height * HEIGHT_SLACK or highest(size), size[0], radius, top).gain)

    nearest = line.nearest_sizes(place)
    # 0.01 mil for rounding
    least = {size: _Loop(min(lowest(size) + 100, highest(size)), size[0], radius) for size in nearest}
    smallest = min(least.values(), key=lambda loop: loop.gain)
    if missing < smallest.gain:
        tuning.update({"reason": "small", "least": round(smallest.gain), "least_height": round(smallest.height)})
        return
    # What the tolerance allows stays: in every loop the lines are apart, so none is
    # added that is not needed. But one is never lower than a loop should be
    usual = min((_Loop(min(LOOP_SIDE * size[0] / math.sqrt(2), (LOOP_GAP - 1) * size[1], highest(size)), size[0], radius)
                 for size in nearest), key=lambda loop: loop.gain)
    short, missing = missing, min(missing, max(missing - TOLERANCE_KEPT * tolerance, usual.gain, smallest.gain))

    def tried(size, most, top):
        """The numbers of loops to try, in order: first the most that have
        long sides and keep to LOOP_GAP, or if none do the fewest that keep
        to it, then fewer and higher ones."""
        heights = {n: _loop_adding(missing / n, size[0], radius, top).height
                   for n in range(most, fewest(size, top) - 1, -1)}
        low = [n for n in heights if heights[n] <= (LOOP_GAP - 1) * size[1] + 1]
        return ([n for n in low if heights[n] * math.sqrt(2) >= LOOP_SIDE * size[0] - 2] or low[-1:]) + [
            n for n in heights if n not in low]

    def sized(size, gain, top):
        """The loop that adds gain, or without it the highest."""
        return _loop_adding(gain, size[0], radius, top) if gain else _Loop(highest(size), size[0], radius, top)

    def lay(gain, count, low_too=True, high_too=False, reach=math.inf, top=LOOP_TOPS[-1]):
        """count loops that each add gain, or without it are as high as they
        may be, with a top of so many widths; low_too: also where that makes their sides short, high_too:
        also higher than they may be."""
        def shape(size):
            loop = sized(size, gain, top)
            fits = high_too or not gain or loop.height <= highest(size) * HEIGHT_SLACK + 1
            return loop if fits and (low_too or loop.height >= lowest(size) - 1) else None
        return line.lay_at(shape, count, at) if at else line.lay(shape, count, place, reach)

    # Within LOOP_REACH if there is room, otherwise as near to the place as there is.
    # Higher loops come before ones with a shorter top: they save more room. Further
    # away the shortest tops come first, as the loops then end nearer.
    # For the size next to the place first; where the line is wider than that, only
    # loops high enough for it
    laid: List[Tuple[dict, int, _Loop]] = []
    count = -1
    ways = [(math.inf, top) for top in LOOP_TOPS] if at else (
        [(LOOP_REACH, top) for top in LOOP_TOPS] + [(math.inf, top) for top in reversed(LOOP_TOPS)])
    for (reach, top), size in itertools.product(ways, nearest):
        most = math.floor(missing / least[size].gain)
        if not most:
            continue
        if height:
            # More loops, lower ones, may fit where the fewest do not
            counts = [fewest(size, top)] + list(range(fewest(size, top) + 1, most + 1))
        else:
            counts = tried(size, most, top)
            if reach > LOOP_REACH and not at:
                # Few high ones reach less far
                counts.sort()
        for count in counts:
            laid = lay(missing / count, count, bool(height) and count == fewest(size, top), reach=reach, top=top)
            if len(laid) == count:
                break
        if len(laid) == count:
            break
    else:
        size = max(nearest)
        raise PairError(_no_room_to_match(
            name, short, missing, size, highest(size), fewest(size, LOOP_TOPS[-1]),
            None if at else line.point(sum(place) / 2), lay, lambda gain: sized(size, gain, LOOP_TOPS[-1])))

    # Every loop is a whole number of units high; the last one makes up for the rounding
    straight, start, _ = laid[-1]
    w = line.width(straight)
    rest = missing - (_length(line.with_loops(laid[:-1])) - line.length)
    guess, unit = _loop_adding(rest, w, radius, top).height, 1 / math.hypot(*DIRS[straight["d"]])
    pieces = min((line.with_loops(laid[:-1] + [(straight, start, _Loop(guess + i * unit, w, radius, top))])
                  for i in range(-3, 4)), key=lambda made: abs(_length(made) - lengths[name] - missing))
    plan[f"{name}_pieces"] = pieces

    ends = []
    for straight, start, loop in laid:
        along = line.start[straight["index"]] + start * math.hypot(*DIRS[straight["d"]])
        corners = line.corners(straight, start, loop)
        ends += [(along, corners[0]), (along + math.dist(corners[0], corners[3]), corners[3])]
    (low, first), (high, last) = min(ends), max(ends)
    tuning.update({"loops": count, "height": round(laid[0][2].height), "from": first, "to": last,
                   "length_before": round(lengths[name]), "added": round(_length(pieces) - lengths[name]),
                   "mismatch_at": line.point(sum(place) / 2),
                   "distance": round(max(high - place[1], place[0] - low, 0)),
                   "gap": round(max(loop.height + line.size(straight)[1] for straight, _, loop in laid)),
                   "gaps": max(1 + loop.height / line.size(straight)[1] for straight, _, loop in laid),
                   "top": round(min(loop.top for _, _, loop in laid)), "tops": top,
                   "short_sides": any(loop.height * math.sqrt(2) < line.width(straight) - 200
                                      for straight, _, loop in laid)})
    if sizes:
        tuning["width"] = max(line.width(straight) for straight, _, _ in laid)


def uncoupled_length(plan: dict, sizes: List[Tuple[int, int]]) -> int:
    """The length of both lines, added up, over which they are further apart
    than their gap. sizes has the (width, gap)s of the pair."""
    gaps: dict = {}
    for width, gap in sizes:
        gaps[width] = max(gap, gaps.get(width, 0))
    widest = max(gaps.values())
    lines = [[(chord, piece["width"]) for piece in plan[f"{name}_pieces"] for chord in _chords(piece, 5)]
             for name in "pn"]

    def apart(a, b, beside):
        """What of the segment from a to b is further away than the gap. The
        distance to another segment is greatest at one of its ends."""
        whole = math.dist(a, b)
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        away = [(_from_line(middle, *other) - limit, other, limit) for other, limit in beside]
        # Only these reach any of it
        beside = [(other, limit) for off, other, limit in away if off <= whole / 2]
        if not beside:
            return whole
        if any(max(_from_line(a, *other), _from_line(b, *other)) <= limit for other, limit in beside):
            return 0
        if whole <= COUPLED_STEP:
            return whole if min(off for off, _, _ in away) > 0 else 0
        return apart(a, middle, beside) + apart(middle, b, beside)

    total = 0
    for line, other in (lines, lines[::-1]):
        for chord, width in line:
            gap = gaps.get(width, widest)
            total += apart(chord[:2], chord[2:], [((o[:2], o[2:]), gap + (width + w) / 2 + COUPLED) for o, w in other])
    return round(total)


def _no_room_to_match(name: str, short: float, missing: float, size: Tuple[int, int], height: float, fewest: int,
                      where: Optional[Point], lay, sized) -> str:
    """Why the loops do not fit, and the height that would. The line is short
    by so much, of which missing has to be added; where is None when tune_at
    chose the place."""
    def mil(v):
        return f"{v / 10000:.6g}"

    loop = sized(None)
    fits = min(len(lay(None, fewest)), fewest - 1)
    room = f"has room for {fits} loop{'s' if fits > 1 else ''}" if fits else "has no room for a loop"
    place = ("the straight part nearest to tune_at" if where is None else
             f"the pair, whose lengths part at {mil(where[0])}, {mil(where[1])} mil,")
    message = (f"not enough room to match the lengths: line {name.upper()} is {mil(round(short))} mil shorter, and "
               f"{place} {room} {mil(height)} mil high. "
               f"{mil(round(missing - fits * loop.gain))} mil would still be missing"
               f"{' to be within the tolerance' if missing < short else ''}. ")
    for count in range(fits, 0, -1):
        higher = sized(missing / count)
        if len(lay(missing / count, count, high_too=True)) == count:
            # Rounded up to 0.1 mil
            message += f"A tune_height of {math.ceil(higher.height / 1000) / 10:g} mil would fit"
            gaps = 1 + higher.height / size[1]
            if gaps > LOOP_WIDEST_GAP + 0.05:
                message += (f", but in the loops the lines would be {gaps:.1f} times their gap apart, which should be at "
                            f"most {LOOP_WIDEST_GAP}: a longer straight part is better")
            return message
    return message + ("No other tune_height fits either: give the pair a longer straight part"
                      + ("" if where else " there or move tune_at"))


def piece_records(pieces: List[dict], layer: str, net: str) -> List[str]:
    """The pieces as the bridge's route command takes them:
    T|layer|width|x1|y1|x2|y2|net and A|layer|width|xc|yc|r|a1|a2|net, angles
    in thousandths of a degree, counter-clockwise from a1 to a2."""
    records = []
    for piece in pieces:
        if piece["kind"] == "arc":
            shape = ("A", layer, piece["width"], *piece["center"], piece["radius"],
                     round(piece["start_angle"] * 1000), round(piece["end_angle"] * 1000))
        else:
            shape = ("T", layer, piece["width"], *piece["from"], *piece["to"])
        records.append("|".join(str(v) for v in shape + (net,)))
    return records


def plan_pair(start: dict, waypoints: List[Point], end: Optional[dict], width: int, gap: int,
              chamfer: int = 0, radius: int = 0, match: Optional[dict] = None,
              changes: Optional[List[dict]] = None) -> dict:
    """The pair's tracks.

    start and end are {"p": (x, y), "n": (x, y), "p_pad", "n_pad": (x size,
    y size, rotation in degrees), "exit": "" or a key of EXITS}; end None
    leaves the pair open at the last waypoint. waypoints are points of the
    centre line; one within ALIGN of a straight line from the point before
    it is moved onto that line. chamfer is what is cut off each leg of a
    right angle; with radius every corner is an arc instead, of that radius
    on the centre line. match, {"tolerance", "height", "at"}, each of them
    optional, lengthens the shorter line with loops unless the lengths differ
    by no more than the tolerance, and only until they are within it (within
    TOLERANCE_KEPT of it): loops as near as there is room to where the
    lengths part, or on the straight nearest to the point at. With height the fewest loops up to
    that high; without, ones that keep the lines within twice their gap in the
    loops, or where those do not fit fewer ones up to 3 times, and then ones
    with a top of less than 3 widths; where they have
    to go further than LOOP_REACH as few and as short as that allows. changes, {"at",
    "width", "gap", "length"} each and in order along the pair, are tapers of
    that length to another width and gap: at is the middle, moved onto the
    centre line. width and gap are those up to the first one.

    Returns {"p", "n": [(x1, y1, x2, y2)], "p_pieces", "n_pieces",
    "p_length", "n_length", "start_converge", "end_converge"}. The pieces are
    the whole line in order: {"kind": "track", "width", "from", "to"} and
    {"kind": "arc", "width", "from", "to", "center", "radius", "start_angle",
    "end_angle"}, the arc counter-clockwise from start_angle to end_angle
    (degrees) whichever way the line runs, from and to in the line's own
    direction. "p" and "n" are the tracks among them. With match also
    "tuning": {"loops", "line": the shorter one, "difference_before": P less
    N}, and with loops {"height", "from", "to" (where the first loop starts
    and the last one ends), "length_before", "added", "mismatch_at",
    "distance" (from there along the line to the far end of the loops), "gap"
    (between the lines in the loops), "gaps" (how many times the usual one),
    "short_sides" (a side is under one width long)}; without, {"reason":
    "equal", "tolerance" or "small"} and for the last {"least": what the
    smallest loop adds, "least_height"}. With changes also "width_changes":
    for each {"from", "to" (the ends of the taper on the centre line),
    "along" (their distances along "centre"), "width", "gap" (both before and
    after)}; "centre", the pieces of the centre line from between the start
    pads to between the end pads; and with loops tuning["width"], the
    greatest width of the line they are on. Raises PairError.
    """
    changes = changes or []
    sizes = [(width, gap)] + [(change["width"], change["gap"]) for change in changes]
    if min(min(size) for size in sizes) <= 0:
        raise PairError("the width and the gap must be positive")
    if any(change["length"] < TAPER_STEPS for change in changes):
        raise PairError("the length of a width change must be positive")
    if not waypoints and end is None:
        raise PairError("give waypoints, end pads or both")
    if radius and chamfer:
        raise PairError("give corner_radius or corner_chamfer, not both: a corner is either an arc or cut at 45 degrees")
    width, gap = max(sizes, key=lambda size: 2 * size[0] + size[1])
    pitch = width + gap
    if radius and 2 * radius < pitch + width:
        raise PairError(f"corner_radius {radius / 10000:g} mil is too small for this pair: the inner line needs at least "
                        f"{(pitch + width) / 20000:g} mil (half of width + gap, and half the width)")

    def middle(e):
        return (e["p"][0] + e["n"][0]) // 2, (e["p"][1] + e["n"][1]) // 2

    def fan(e, size, towards, axis=None):
        d = exit_direction(e["p"], e["n"], towards, e.get("exit", ""))
        return _Fan(e["p"], e["n"], e["p_pad"], e["n_pad"], d, *size, axis, radius)

    first = fan(start, sizes[0], waypoints[0] if waypoints else middle(end))
    before, given, waypoints = first.centre, waypoints, []
    for point in given:
        before = _aligned(point, before)
        waypoints.append(before)
    last = None
    if end:
        last = fan(end, sizes[-1], given[-1] if given else middle(start))
        if 0 < math.dist(_onto(last.mid, before, last.d), last.mid) <= ALIGN:
            last = fan(end, sizes[-1], given[-1] if given else middle(start), before)
        # Travelling in at the end, left and right are the other way round
        if last.p_left == first.p_left:
            raise PairError("the two lines would cross: at the end pads P and N are on the other sides. Swap the "
                            "pads in the schematic, or cross the pair over with vias")

    # One pitch straight on at the gap before the first turn. An arc needs
    # more: its own length, and as much again for the line's arc at the pads.
    # Waypoints near the pads may leave room for less
    tangent = radius * TANGENT[1]
    problems = []
    for arcs in (2 * tangent, tangent, 0):
        leads = [max(sum(size), arcs) for size in (sizes[0], sizes[-1])]
        try:
            plan, runs, run_sizes = _route(first, waypoints, last, sizes, changes, chamfer, radius, leads)
            break
        except PairError as e:
            problems.append(e)
    else:
        raise next((e for e in problems if isinstance(e, NoRoomError)), problems[0])
    if match is not None:
        _match_lengths(plan, runs, first.p_left, *run_sizes[0], radius, **match, sizes=run_sizes if changes else None)
        _measure(plan)
    return plan


def _measure(plan: dict) -> None:
    """The tracks and lengths of the plan's pieces. Raises PairError when the
    lines cross."""
    for name in "pn":
        pieces = plan[f"{name}_pieces"]
        plan[name] = [piece["from"] + piece["to"] for piece in pieces if piece["kind"] == "track"]
        plan[f"{name}_length"] = round(_length(pieces))
    p, n = ([s for piece in plan[f"{name}_pieces"] for s in _chords(piece)] for name in "pn")
    if any(_cross_over(s, t) for s in p for t in n):
        raise PairError("the route crosses itself: the waypoints lead the pair back over its own track")


def _mil(v: float) -> str:
    return f"{round(v) / 10000:.6g}"


def _beside_pieces(pieces: List[dict], p: Point) -> List[float]:
    """How far a point is from each of the pieces."""
    return [min(_apart(p + p, chord) for chord in _chords(piece, 5)) for piece in pieces]


class _Taper:
    """A change of the pair's width and gap on a straight part of its centre
    line, from start to stop (whole steps in direction d from a).

    Both lines get TAPER_STEPS pieces, each with the width in the middle of
    its step. Two pieces meet where the wider one has the gap wanted there, so
    the gap is never less than that, and more by the width of one step at
    most. Next to the thinner end the line itself moves out to where the
    first piece starts; its last bit for that, one step long, is the lead."""

    def __init__(self, change: dict, before: Tuple[int, int], a: Point, d: int):
        self.a, self.d = a, d
        self.before, self.after = before, (change["width"], change["gap"])
        self.steps = _steps(change["length"], d)
        lead = _steps(change["length"] / TAPER_STEPS, d)
        self.lead_in = lead if self.after[0] > before[0] else 0
        self.lead_out = lead if self.after[0] < before[0] else 0
        self.start = 0

    def put(self, start: int) -> None:
        self.start, self.stop = start, start + self.steps
        # With the leads: the pair is as before up to low and as after from high
        self.low, self.high = self.start - self.lead_in, self.stop + self.lead_out

    def end(self, steps: int) -> Point:
        return _step(self.a, self.d, steps)

    def pieces(self, left: bool) -> List[dict]:
        """The pieces of one line, with the lead."""
        def at(k):
            return [a + (b - a) * k / TAPER_STEPS for a, b in zip(self.before, self.after)]

        widths = [round(at(k + 0.5)[0]) for k in range(TAPER_STEPS)]
        first = _offset(self.end(self.low), self.d, left, sum(self.before))
        last = _offset(self.end(self.high), self.d, left, sum(self.after))
        side = DIRS[(self.d + (2 if left else -2)) % 8]
        joints = []
        for k in range(TAPER_STEPS + 1):
            along = self.start + self.steps * k / TAPER_STEPS
            wider = max(widths[max(k - 1, 0):k + 1])
            out = (wider + at(k)[1]) / 2 / math.hypot(*side)
            joints.append(tuple(round(self.a[i] + DIRS[self.d][i] * along + side[i] * out) for i in (0, 1)))
        # At the thicker end, or both when the width stays, the line goes on from here
        if self.lead_in:
            joints.insert(0, first)
            widths.insert(0, self.before[0])
        else:
            joints[0] = first
        if self.lead_out:
            joints.append(last)
            widths.append(self.after[0])
        else:
            joints[-1] = last
        return [{"kind": "track", "width": w, "from": p, "to": q} for w, p, q in zip(widths, joints, joints[1:])]


def _place_tapers(changes: List[dict], sizes: List[Tuple[int, int]], centre: List[dict],
                  straights: Dict[int, tuple]) -> List[Tuple[int, _Taper]]:
    """The tapers with the index of the centre line's piece each is on.
    straights has (corner, direction, first and last step along it) for the
    pieces they may lie on. Raises PairError for one that does not fit."""
    placed: List[Tuple[int, _Taper]] = []
    for i, (change, size) in enumerate(zip(changes, sizes), 1):
        at = change["at"]
        name = f"width change {i} at {_mil(at[0])}, {_mil(at[1])} mil"
        away = _beside_pieces(centre, at)
        on = min(range(len(centre)), key=away.__getitem__)
        if away[on] > sum(size):
            raise PairError(f"{name} is {_mil(away[on])} mil from the pair's centre line: give a point on it")
        if on not in straights:
            raise PairError(f"{name} is in a corner of the pair or where its lines converge at the pads: the width "
                            "changes on a straight part")
        a, d, low, high = straights[on]
        size_of_step = math.hypot(*DIRS[d])
        taper = _Taper(change, size, a, d)
        middle = _dot(DIRS[d], _sub(at, a)) / _dot(DIRS[d], DIRS[d])
        beside = "a corner or the pads"
        if placed and placed[-1][0] >= on:
            before = placed[-1][1]
            if placed[-1][0] > on or middle <= (before.start + before.stop) / 2:
                raise PairError(f"{name} comes before width change {i - 1} on the pair's way: list them in order from "
                                "the start pads")
            low, beside = before.high, f"width change {i - 1}"
        taper.put(round(middle - taper.steps / 2))
        short = max(low - taper.low, taper.high - high)
        if short > 0:
            needs, room = taper.high - taper.low, high - low
            text = f"not enough room for {name}: it takes {_mil(needs * size_of_step)} mil of straight line, "
            if needs > room:
                raise PairError(text + f"the pair is straight for {_mil(room * size_of_step)} mil there, "
                                       f"{_mil((needs - room) * size_of_step)} mil too little. Give it a shorter length "
                                       "or another place")
            raise PairError(text + f"and reaches {_mil(short * size_of_step)} mil into {beside}. Move it away by "
                                   "that much")
        placed.append((on, taper))
    return placed


def _route(first: _Fan, waypoints: List[Point], last: Optional[_Fan], sizes: List[Tuple[int, int]],
           changes: List[dict], chamfer: int, radius: int,
           leads: List[float]) -> Tuple[dict, List[tuple], List[Tuple[int, int]]]:
    """plan_pair's result, with the pair going straight on for leads after the
    start and before the end pads; the straight parts of the centre line for
    _Tuning; and the (width, pitch) on each of them. sizes are the (width,
    gap) before each change and after the last."""
    points = [first.centre, _step(first.centre, first.d, _steps(leads[0], first.d))] + list(waypoints)
    if last:
        points += [_step(last.centre, last.d, _steps(leads[1], last.d)), last.centre]
    arriving = (last.d + 4) % 8 if last else None
    keep = (first.lead_out, last.lead_out if last else 0)
    try:
        corners = _merge(_centre_line(points, first.d, arriving, radius, keep))
    except PairError:
        # Without the arcs, to tell a corner that lacks room from a route that turns back
        corners = _merge(_centre_line(points, first.d, arriving))
    whole = [(a, _direction(a, b)) for a, b in zip(corners, corners[1:])]
    if not radius:
        # A corner behind a change is cut by the pair's pitch there
        legs = [{"kind": "track", "from": a, "to": b} for a, b in zip(corners, corners[1:])]
        behind = [min(range(len(legs)), key=_beside_pieces(legs, change["at"]).__getitem__) for change in changes]
        corners = _cut_corners(corners, [chamfer or CHAMFER_PITCHES * sum(sizes[sum(leg <= k for leg in behind)])
                                         for k in range(len(legs) - 1)])
    segments = [(a, _direction(a, b)) for a, b in zip(corners, corners[1:])]
    # What cuts off a right angle belongs to the corner
    runs = [(a, b, d, any(d == e and not _cross(DIRS[d], _sub(a, c)) for c, e in whole))
            for (a, d), b in zip(segments, corners[1:])]
    turns = [_turn(d1, d2) for (_, d1), (_, d2) in zip(segments, segments[1:])]
    taken = [keep[0]] + [radius * TANGENT[turn] if radius else 0 for turn in turns] + [keep[1]]
    tapers, centre, along = _tapers_on(first, last, runs, turns, taken, sizes, changes, radius)

    # The corners of each line, (corner, direction the line goes on in from it, how it is rounded), in
    # one path for each size; and where in them each of the pair's own corners is
    paths = []
    for i, left in enumerate((first.p_left, not first.p_left)):
        origin, edge, slant, joint = first.lines[i]
        path = [[(origin, first.d, None), (edge, slant, min(radius * TANGENT[1], first.lead_in) or None),
                 (joint, first.d, radius * TANGENT[1] or None)]]
        bends = []
        for k, (q, d) in enumerate(segments):
            if k:
                pitch = sum(sizes[len(path) - 1])
                before, e = segments[k - 1]
                bends.append((len(path) - 1, len(path[-1])))
                path[-1].append((_meet(_offset(before, e, left, pitch), e, _offset(q, d, left, pitch), d), d, None))
            for taper in tapers[k]:
                path[-1].append((_offset(taper.end(taper.low), d, left, sum(taper.before)), None, None))
                path.append([(_offset(taper.end(taper.high), d, left, sum(taper.after)), d, None)])
        if last:
            origin, edge, slant, joint = last.lines[i]
            path[-1] += [(joint, (slant + 4) % 8, radius * TANGENT[1] or None),
                         (edge, (last.d + 4) % 8, min(radius * TANGENT[1], last.lead_in) or None), (origin, None, None)]
        else:
            path[-1].append((_offset(corners[-1], segments[-1][1], left, sum(sizes[-1])), None, None))
        for part in path:
            for (a, d, _), (b, _, _) in zip(part, part[1:]):
                if a != b and _direction(a, b) != d:
                    raise NoRoomError(_no_room(a, "corner_radius" if radius else "corner_chamfer"))
        paths.append(path)
    if radius:
        for k, (a, b) in enumerate(zip(corners, corners[1:])):
            if taken[k] + taken[k + 1] > math.dist(a, b) + SNAP:
                raise NoRoomError(_no_room(a if k else b, "corner_radius"))
        for (part, spot), corner, (_, d1), (_, d2) in zip(bends, corners[1:], segments, segments[1:]):
            width, pitch = sizes[part][0], sum(sizes[part])
            inner = (2 * radius - pitch) // 2
            p_inside = (_cross(DIRS[d1], DIRS[d2]) > 0) == first.p_left
            lines = [(path[part][spot][0], inner if inside else inner + pitch)
                     for path, inside in zip(paths, (p_inside, not p_inside))]
            for path, arc in zip(paths, _round_corner(corner, d1, d2, radius, lines, width)):
                path[part][spot] = path[part][spot][:2] + (arc,)

    result = {"start_converge": first.slant_length, "end_converge": last.slant_length if last else None}
    every = [taper for on in tapers for taper in on]
    for name, path, left in zip("pn", paths, (first.p_left, not first.p_left)):
        pieces = []
        for part, (width, _), taper in zip(path, sizes, every + [None]):
            pieces += _line_pieces(part, width) + (taper.pieces(left) if taper else [])
        result[f"{name}_pieces"] = pieces
    if changes:
        result["centre"] = centre
        result["width_changes"] = [{"from": taper.end(taper.start), "to": taper.end(taper.stop), "along": ends,
                                    **{key: (taper.before[i], taper.after[i]) for i, key in enumerate(("width", "gap"))}}
                                   for taper, ends in zip(every, along)]
    _measure(result)

    # The straight parts between the tapers
    parts, on_parts, zone = [], [], 0
    for (a, b, d, straight), on in zip(runs, tapers):
        for taper in on:
            parts.append((a, taper.end(taper.low), d, straight))
            on_parts.append(zone)
            a, zone = taper.end(taper.high), zone + 1
        parts.append((a, b, d, straight))
        on_parts.append(zone)
    return result, parts, [(sizes[zone][0], sum(sizes[zone])) for zone in on_parts]


def _tapers_on(first: _Fan, last: Optional[_Fan], runs: List[tuple], turns: List[int], taken: List[float],
               sizes: List[Tuple[int, int]], changes: List[dict],
               radius: int) -> Tuple[List[List[_Taper]], List[dict], List[Tuple[float, float]]]:
    """For each run the tapers on it, the pieces of the centre line, and where
    along them each taper starts and ends."""
    tapers: List[List[_Taper]] = [[] for _ in runs]
    if not changes:
        return tapers, [], []
    centre, straights = [], {}
    # Without arcs the inner line turns this much before the corner of the centre line
    turn = max(sum(size) for size in sizes) / 2 * TANGENT[1] + SNAP

    def track(a, b):
        if a != b:
            centre.append({"kind": "track", "width": 0, "from": a, "to": b})

    at = first.mid
    track(at, runs[0][0])
    for k, (a, b, d, straight) in enumerate(runs):
        size = math.hypot(*DIRS[d])
        room = [take if radius else turn if corner else 0
                for take, corner in ((taken[k], k > 0), (taken[k + 1], k < len(turns)))]
        low, high = math.ceil(room[0] / size), math.floor((math.dist(a, b) - room[1]) / size + 1e-6)
        arc = None
        if radius and k < len(turns):
            arc = _round_corner(b, d, runs[k + 1][2], radius, [(b, radius)], 0)[0]
        at, to = centre[-1]["to"] if centre else a, arc["from"] if arc else b
        if _dot(_sub(to, at), DIRS[d]) > 0:
            track(at, to)
            if straight and low < high:
                straights[len(centre) - 1] = (a, d, low, high, k)
        if arc:
            centre.append(arc)
    if last:
        track(centre[-1]["to"], last.mid)
    starts = [0.0]
    for piece in centre:
        starts.append(starts[-1] + piece_length(piece))
    along = []
    for on, taper in _place_tapers(changes, sizes, centre, {i: s[:4] for i, s in straights.items()}):
        tapers[straights[on][4]].append(taper)
        along.append(tuple(starts[on] + math.dist(centre[on]["from"], taper.end(n)) for n in (taper.start, taper.stop)))
    return tapers, centre, along


def point_along(pieces: List[dict], at: float) -> Point:
    """The point at this length along a line."""
    for piece in pieces:
        size = piece_length(piece)
        if at <= size or piece is pieces[-1]:
            break
        at -= size
    part = max(0, min(1, at / (size or 1)))
    if piece["kind"] == "track":
        return tuple(round(a + part * (b - a)) for a, b in zip(piece["from"], piece["to"]))
    (x, y), r, first = piece["center"], piece["radius"], piece["start_angle"]
    sweep = (piece["end_angle"] - first) % 360
    start = math.radians(first)
    if math.dist((x + r * math.cos(start), y + r * math.sin(start)), piece["from"]) > r * math.radians(sweep) / 2:
        part = 1 - part
    angle = math.radians(first + part * sweep)
    return round(x + r * math.cos(angle)), round(y + r * math.sin(angle))


def stack_samples(plan: dict, change: dict) -> List[Tuple[float, Point]]:
    """Points on the centre line of a plan at one of its width changes and
    STACK_REACH to either side, in order, each with its place along the line."""
    start, stop = change["along"]
    whole = _length(plan["centre"])
    before = [start - i * STACK_STEP for i in range(STACK_REACH // STACK_STEP, 0, -1)]
    inside = [start + i * STACK_STEP for i in range(math.ceil((stop - start) / STACK_STEP))]
    after = [stop + i * STACK_STEP for i in range(STACK_REACH // STACK_STEP + 1)]
    return [(at, point_along(plan["centre"], at)) for at in before + inside + after if 0 <= at <= whole]


def stack_border(change: dict, places: List[float], areas: List[Optional[Tuple[str, str]]]) -> dict:
    """Where the layer stack changes nearest to a width change, from the board
    area, (stack, name), at each place along the line; None where it could
    not be read.

    Returns {"distance": from the nearer end of the taper to there along the
    line, 0 when it is in the taper, None when no such place was found,
    "before", "after": the areas there, or the taper's own; "read": whether
    every area up to there was read}."""
    start, stop = change["along"]

    def away(at):
        return max(start - at, at - stop, 0)

    at_taper = next((area for at, area in zip(places, areas) if at >= stop), areas[-1] if areas else None)
    found = {"distance": None, "before": at_taper, "after": at_taper}
    for (at, a), (then, b) in zip(zip(places, areas), zip(places[1:], areas[1:])):
        # Two areas with the same stack are no border for the pair
        if a and b and (a[0] or a[1]) != (b[0] or b[1]):
            distance = away((at + then) / 2)
            if found["distance"] is None or distance < found["distance"]:
                found = {"distance": distance, "before": a, "after": b}
    unread = [away(at) for at, area in zip(places, areas) if not area]
    found["read"] = bool(areas) and (not unread or found["distance"] is not None and found["distance"] < min(unread))
    return found
