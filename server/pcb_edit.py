"""Checking and encoding delete_pcb_objects and modify_pcb_objects requests.

Objects are picked by kind, net, layer and area, or as a group's copper by
designators; every filter given must match. Area is [x1, y1, x2, y2] in mils
from the board origin, and an object matches when it lies inside it. Values
go to Altium in internal units (10000 per mil), so the Pascal side never
parses a decimal. Without non_copper only copper is matched: objects on
copper layers and vias, never keepouts, pads or anything of a component.
With non_copper only the rest is: tracks, arcs, fills and regions on the
Keep-Out Layer or a mechanical layer, or keepouts on a copper layer, always
on the one layer given.
"""
from typing import Optional, Tuple

COORD_PER_MIL = 10000
# "cutout" is a polygon pour cutout: matched only when asked for by name
KINDS = ("track", "arc", "via", "polygon", "region", "fill", "cutout")
DEFAULT_KINDS = ("track", "arc", "via", "polygon", "region", "fill")
# what non_copper matches: keepout and mechanical drawing has no vias or pours
NON_COPPER_KINDS = ("track", "arc", "region", "fill")
# what move_mils moves; a polygon or a cutout would have to pour again
MOVABLE_KINDS = ("track", "arc", "via", "region", "fill")
MAX_MOVE_MILS = 100000


def _coord(v) -> int:
    return int(round(float(v) * COORD_PER_MIL))


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def normal_kinds(kinds):
    """The kinds asked for, lower case; None or [] means DEFAULT_KINDS."""
    if kinds is None or kinds == []:
        return list(DEFAULT_KINDS)
    if isinstance(kinds, str):
        kinds = [kinds]
    return [str(k).strip().lower() for k in kinds]


def filters(kinds, net: str, layer: str, area, designators=None, margin_mils=40,
            include_locked=False, non_copper=False) -> Tuple[Optional[dict], str]:
    """The request's filter fields, or None and what is wrong. With
    non_copper a layer must be given: without one the match would take the
    board outline on every mechanical layer."""
    if non_copper:
        kinds = list(NON_COPPER_KINDS) if kinds is None or kinds == [] else normal_kinds(kinds)
        if any(k not in NON_COPPER_KINDS for k in kinds):
            return None, f"with non_copper, kinds are some of {', '.join(NON_COPPER_KINDS)}"
        if not (layer or "").strip():
            return None, ("non_copper needs a layer: the Keep-Out Layer, a mechanical layer "
                          "(\"Mechanical 13\" or its name in the stack), or a copper layer for its keepouts")
    kinds = normal_kinds(kinds)
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        return None, f"kinds are some of {', '.join(KINDS)}"
    for name, v in (("net", net), ("layer", layer)):
        if any(c in (v or "") for c in '|"\r\n'):
            return None, f"{name} cannot contain | \" or a line break"
    encoded_area = ""
    if area is not None:
        if not isinstance(area, (list, tuple)) or len(area) != 4 or not all(_number(v) for v in area):
            return None, "area is [x1, y1, x2, y2] in mils"
        x1, y1, x2, y2 = area
        x1, x2 = sorted((x1, x2))
        y1, y2 = sorted((y1, y2))
        if x1 == x2 or y1 == y2:
            return None, "area has no size"
        if max(abs(v) for v in (x1, y1, x2, y2)) > 100000:
            return None, "area must lie within ±100,000 mil"
        encoded_area = "|".join(str(_coord(v)) for v in (x1, y1, x2, y2))
    if designators is not None:
        if isinstance(designators, str):
            designators = [designators]
        if not isinstance(designators, list) or not all(isinstance(d, str) and d.strip() for d in designators):
            return None, "designators must be a list of names"
        if any(c in d for d in designators for c in ';|"'):
            return None, "designators cannot contain ; | or \""
    if not _number(margin_mils) or not 0 <= margin_mils <= 10000:
        return None, "margin_mils must be a number from 0 to 10000"
    fields = {"kinds": "|" + "|".join(dict.fromkeys(kinds)) + "|", "net": net or "",
              "layer": layer or "", "area": encoded_area,
              "designators": ";".join(d.strip() for d in designators or []),
              "margin": str(_coord(margin_mils)),
              "include_locked": "true" if include_locked else "false"}
    if non_copper:
        # left out otherwise: Altium reads a missing field as false
        fields["non_copper"] = "true"
    return fields, ""


def narrowed(kinds, net: str, layer: str, area, designators=None) -> bool:
    """Whether anything narrows the match below all the copper on the board."""
    return bool(net or layer or area is not None or designators
                or not set(DEFAULT_KINDS) <= set(normal_kinds(kinds)))


def move_error(kinds, move_mils) -> str:
    """What is wrong with moving these kinds, or "". Pours are not moved:
    one asked for by name is refused, one matched by default stays put and
    is counted."""
    if move_mils is None:
        return ""
    named = [k for k in normal_kinds(kinds) if k not in MOVABLE_KINDS] if kinds else []
    if named:
        return (f"move_mils does not move {', '.join(dict.fromkeys(named))}: a pour would have to pour "
                "again; move its outline in Altium and repour")
    return ""


def changes(width_mils=None, via_diameter_mils=None, via_hole_mils=None, new_net=None,
            new_layer: str = "", move_mils=None, non_copper=False) -> Tuple[Optional[dict], str]:
    """The request's change fields, or None and what is wrong. A hole given
    alone, or a diameter given alone, is checked against each via's other
    size in Altium. move_mils is [dx, dy] in mils; keepouts and mechanical
    objects (non_copper) have no net to change."""
    if non_copper and new_net is not None:
        return None, "new_net does not apply with non_copper: keepouts and mechanical objects have no net"
    move = None
    if move_mils is not None:
        if (not isinstance(move_mils, (list, tuple)) or len(move_mils) != 2
                or not all(_number(v) for v in move_mils)):
            return None, "move_mils is [dx, dy] in mils"
        if any(abs(v) > MAX_MOVE_MILS for v in move_mils):
            return None, "move_mils must lie within ±100,000 mil"
        move = [_coord(v) for v in move_mils]
        if move == [0, 0]:
            return None, "move_mils [0, 0] moves nothing"
    for name, v in (("width_mils", width_mils), ("via_diameter_mils", via_diameter_mils),
                    ("via_hole_mils", via_hole_mils)):
        if v is not None and (not _number(v) or v <= 0):
            return None, f"{name} must be a positive number"
    if via_diameter_mils is not None and via_hole_mils is not None and via_hole_mils >= via_diameter_mils:
        return None, "via_hole_mils must be smaller than via_diameter_mils"
    if new_net is not None and any(c in str(new_net) for c in '|"\r\n'):
        return None, "new_net cannot contain | \" or a line break"
    if any(c in (new_layer or "") for c in '|"\r\n'):
        return None, "new_layer cannot contain | \" or a line break"
    if (all(v is None for v in (width_mils, via_diameter_mils, via_hole_mils, new_net)) and not new_layer
            and move is None):
        return None, ("nothing to change: give width_mils, via_diameter_mils, via_hole_mils, new_net, "
                      "new_layer or move_mils")
    fields = {"width": _coord(width_mils) if width_mils is not None else -1,
              "via_size": _coord(via_diameter_mils) if via_diameter_mils is not None else -1,
              "via_hole": _coord(via_hole_mils) if via_hole_mils is not None else -1,
              "set_net": "true" if new_net is not None else "false",
              "new_net": new_net or "", "new_layer": new_layer or ""}
    if move is not None:
        # left out otherwise: Altium reads a missing field as no move
        fields.update({"move": "true", "move_x": move[0], "move_y": move[1]})
    return fields, ""


def moved_to(obj: dict, move_mils) -> Optional[dict]:
    """Where a listed object goes when moved by move_mils: its coordinates
    shifted, or None for a kind move_mils leaves alone."""
    if obj.get("kind") not in MOVABLE_KINDS:
        return None
    dx, dy = move_mils
    out = {}
    for key, d in (("x", dx), ("y", dy), ("x1", dx), ("y1", dy), ("x2", dx), ("y2", dy),
                   ("left", dx), ("right", dx), ("bottom", dy), ("top", dy)):
        if _number(obj.get(key)):
            out[key] = round(obj[key] + d, 4)
    return out
