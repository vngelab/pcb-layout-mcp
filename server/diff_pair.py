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

Everything is in Altium's internal units (10000 per mil) from the board
origin. Every segment is exactly 0, 45 or 90 degrees: a line is kept as an
integer point and one of eight directions, and corners are where two such
lines cross, never a position rounded on its own.
"""
import math
from typing import Dict, List, Optional, Tuple

Point = Tuple[int, int]

# Counter-clockwise from +x, 45 degrees apart
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
EXITS = {"right": 0, "up": 2, "left": 4, "down": 6}
# Cost of a turn of 0, 45 or 90 degrees; sharper ones are not routed
TURN_COST = {0: 0, 1: 1, 2: 4}
# A right angle is cut this many pair pitches from the corner by default
CHAMFER_PITCHES = 3
# A waypoint (or the axis of the end pads) this close to a straight line from
# the point before it is meant to be on it: 1 mil. Coordinates arrive rounded,
# and a jog that small leaves no room for the pair's corners
ALIGN = 10000


class PairError(ValueError):
    pass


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
                 axis: Optional[Point] = None):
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
        if apart > pitch and apart - pad_reach(*p_pad, across) - pad_reach(*n_pad, across) >= gap:
            height = max(height - _dot(u, u) * _steps((apart - pitch) / 2, d), _dot(u, p), _dot(u, n))
        self.lines = []
        for start, left in ((p, self.p_left), (n, not self.p_left)):
            edge = _step(start, d, -(-(height - _dot(u, start)) // _dot(u, u)))
            beside = _offset(self.mid, d, left, pitch)
            slant = (d + (1 if _cross(u, _sub(beside, edge)) > 0 else -1)) % 8
            self.lines.append((start, edge, slant, _meet(edge, slant, beside, d)))
        top = max(_dot(u, line[3]) for line in self.lines)
        self.centre = _step(self.mid, d, -(-(top - _dot(u, self.mid)) // _dot(u, u)))
        self.slant_length = round(max(math.dist(line[1], line[3]) for line in self.lines))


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


def _centre_line(points: List[Point], first: int, last: Optional[int]) -> List[Point]:
    """The corners of the centre line through the points with the least
    turning, leaving in direction first and arriving in direction last."""
    points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    states: Dict[int, Tuple[float, List[Point]]] = {first: (0, [points[0]])}
    for i, b in enumerate(points[1:]):
        after: Dict[int, Tuple[float, List[Point]]] = {}
        for d, (cost, path) in states.items():
            for legs in _legs(points[i], b):
                total, at, here = cost, d, points[i]
                for q in legs:
                    to = _direction(here, q)
                    total += TURN_COST.get(_turn(at, to), math.inf)
                    at, here = to, q
                if total < after.get(at, (math.inf,))[0]:
                    after[at] = (total, path + legs)
        if not after:
            raise PairError(f"waypoint {i + 1 if i < len(points) - 2 else 'at the end'}: the pair would have to turn "
                            "back on itself to reach it. Waypoints lie ahead of the pads, in the direction the "
                            "pair leaves them")
        states = after
    ends = [(cost + (TURN_COST.get(_turn(d, last), math.inf) if last is not None else 0), path)
            for d, (cost, path) in states.items()]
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


def _cut_corners(path: List[Point], chamfer: int) -> List[Point]:
    """The path with every right angle cut at 45 degrees."""
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        d1, d2 = _direction(a, b), _direction(b, c)
        if _turn(d1, d2) == 2:
            shorter = min(max(abs(v) for v in _sub(b, a)), max(abs(v) for v in _sub(c, b)))
            n = min(_steps(chamfer, d1), shorter // 2)
            out += [_step(b, d1, -n), _step(b, d2, n)]
        else:
            out.append(b)
    return _merge(out + [path[-1]])


def plan_pair(start: dict, waypoints: List[Point], end: Optional[dict], width: int, gap: int,
              chamfer: int = 0) -> dict:
    """The pair's tracks.

    start and end are {"p": (x, y), "n": (x, y), "p_pad", "n_pad": (x size,
    y size, rotation in degrees), "exit": "" or a key of EXITS}; end None
    leaves the pair open at the last waypoint. waypoints are points of the
    centre line; one within ALIGN of a straight line from the point before
    it is moved onto that line. Returns {"p", "n": [(x1, y1, x2, y2)], "p_length",
    "n_length", "start_converge", "end_converge"}. Raises PairError.
    """
    if width <= 0 or gap <= 0:
        raise PairError("the width and the gap must be positive")
    if not waypoints and end is None:
        raise PairError("give waypoints, end pads or both")
    pitch = width + gap

    def middle(e):
        return (e["p"][0] + e["n"][0]) // 2, (e["p"][1] + e["n"][1]) // 2

    def fan(e, towards, axis=None):
        d = exit_direction(e["p"], e["n"], towards, e.get("exit", ""))
        return _Fan(e["p"], e["n"], e["p_pad"], e["n_pad"], d, width, gap, axis)

    first = fan(start, waypoints[0] if waypoints else middle(end))
    before, given, waypoints = first.centre, waypoints, []
    for point in given:
        before = _aligned(point, before)
        waypoints.append(before)
    last = None
    if end:
        last = fan(end, given[-1] if given else middle(start))
        if 0 < math.dist(_onto(last.mid, before, last.d), last.mid) <= ALIGN:
            last = fan(end, given[-1] if given else middle(start), before)
    # One pitch straight on at the gap before the first turn
    points = [first.centre, _step(first.centre, first.d, _steps(pitch, first.d))] + list(waypoints)
    if last:
        # Travelling in at the end, left and right are the other way round
        if last.p_left == first.p_left:
            raise PairError("the two lines would cross: at the end pads P and N are on the other sides. Swap the "
                            "pads in the schematic, or cross the pair over with vias")
        points += [_step(last.centre, last.d, _steps(pitch, last.d)), last.centre]
    corners = _merge(_centre_line(points, first.d, (last.d + 4) % 8 if last else None))
    corners = _cut_corners(corners, chamfer or CHAMFER_PITCHES * pitch)
    segments = [(a, _direction(a, b)) for a, b in zip(corners, corners[1:])]

    result = {"start_converge": first.slant_length, "end_converge": last.slant_length if last else None}
    for i, name in enumerate(("p", "n")):
        left = first.p_left if name == "p" else not first.p_left
        origin, edge, slant, joint = first.lines[i]
        # (corner, direction the line goes on in from it)
        path = [(origin, first.d), (edge, slant), (joint, first.d)]
        beside = [(_offset(q, d, left, pitch), d) for q, d in segments]
        for (q1, d1), (q2, d2) in zip(beside, beside[1:]):
            path.append((_meet(q1, d1, q2, d2), d2))
        if last:
            origin, edge, slant, joint = last.lines[i]
            path += [(joint, (slant + 4) % 8), (edge, (last.d + 4) % 8), (origin, None)]
        else:
            path.append((_offset(corners[-1], segments[-1][1], left, pitch), None))
        for (a, d), (b, _) in zip(path, path[1:]):
            if a != b and _direction(a, b) != d:
                raise PairError(f"not enough room for the pair to turn near {a[0] / 10000:g}, {a[1] / 10000:g} mil: "
                                "move the waypoints further apart or further from the pads, or set a smaller "
                                "corner_chamfer")
        clean = _merge([q for q, _ in path])
        result[name] = [a + b for a, b in zip(clean, clean[1:])]
        result[f"{name}_length"] = round(sum(math.dist(a, b) for a, b in zip(clean, clean[1:])))
    if any(_cross_over(s, t) for s in result["p"] for t in result["n"]):
        raise PairError("the route crosses itself: the waypoints lead the pair back over its own track")
    return result
