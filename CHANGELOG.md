# Changelog

## 0.1.0 (unreleased)

Based on upstream altium-mcp v0.8.1.

- The project is renamed to pcb-layout-mcp, and version numbering starts at 0.1.0.
- `route_diff_pair` is new. It routes both lines of a differential pair along one centre line: the pair is at its gap by the edge of the pads where the pads leave room for it, and stays at that gap through the corners. Width and gap come from the differential pair rule for those nets and that layer.
- `place_components`, `set_component_position` and `move_components` can check where a part is before moving it. Pass the position you expect (`expect_x`/`expect_y`, or `expect_positions` for `move_components`), and if a part has been moved since you read it, nothing moves and the reply says where it is now.
- `place_components` and `place_copper` take `dry_run`, which returns what would be placed and leaves the board unchanged. For `place_copper`, nets and layers are checked against the board only in a real call.
- `get_pcb_rules`, `query_objects` and `objects_in_area` take `out_file`. The full result goes to that JSON file and the reply is a short summary.
- `delete_pcb_objects`, `modify_pcb_objects` and `place_copper` take `non_copper` to work on tracks, arcs, fills and regions on the Keep-Out Layer and mechanical layers. `modify_pcb_objects` also takes `move_mils` to move the matched objects, copper included, by an offset.
- With `non_copper`, objects that `place_copper` draws on the Keep-Out Layer are real keepouts, the same as Place > Keepout makes. So are objects that `modify_pcb_objects` moves there.
- `which_rule` accepts a pair where one side matches several objects (up to 200) and takes the nearest one, so you can ask about a via against a copper pour. The pour counts as the regions it poured, not as its outline.
- A query Altium cannot read is reported as an error in any Windows language. Before, on a Windows that does not label the button "OK" in Latin letters, Altium's error dialog stayed open and the query came back empty.
- `place_copper` and `place_polygon_pour` close the outline of a polygon pour. Before, the outline of a selected pour could run to the board origin.
- `render_pcb` draws regions and fills on Multi Layer only when `layers` names it, and under the copper. Before, such a region or fill hid all the copper beneath it.
