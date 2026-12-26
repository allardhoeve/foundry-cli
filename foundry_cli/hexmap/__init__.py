"""Hex maps: labels, hex numbers and calibration anchors on a hex-grid scene.

Everything the tool draws on a scene is a Drawing tagged with
flags.world.hexmap = {"kind": "anchor" | "number" | "label", "hex": "CCRR"}.
The scene keeps its setup and calibration in flags.world.hexmap. The
companion module in module/src/hexmap.js relies on the same flags.
"""

import json

import click

from foundry_cli import documents, lookup
from foundry_cli import scene as scenes
from foundry_cli.commands import Arg, WorkflowGroup, read_command, write_command
from foundry_cli.documents import Documents
from foundry_cli.hexmap import hexgrid, textbox


def _change_name(doc: dict) -> str | None:
    """Name a hexmap Drawing in change records, e.g. "label 0816"."""
    hm = doc.get("flags", {}).get("world", {}).get("hexmap", {})
    return f"{hm.get('kind')} {hm.get('hex')}" if hm else None


documents.NAMERS.append(_change_name)


def find_scene(docs: Documents, name: str) -> dict:
    """The scene with this exact name; fails unless it has a hex grid."""
    scene = scenes.find(docs, name)
    grid_type = scene.get("grid", {}).get("type")
    try:
        hexgrid.orientation_for(grid_type)
    except ValueError:
        raise click.ClickException(
            f"Scene '{name}' does not use a hex grid (grid type {grid_type}). "
            "Set a hexagonal grid in the scene's Grid settings first.") from None
    return scene


def _hexmap_cfg(scene: dict) -> dict:
    return scene.get("flags", {}).get("world", {}).get("hexmap", {})


def drawings(scene: dict, kind: str) -> list[dict]:
    return [d for d in scene.get("drawings", [])
            if d.get("flags", {}).get("world", {}).get("hexmap", {}).get("kind") == kind]


def _require_calibration(docs: Documents, scene: dict) -> dict:
    cfg = _hexmap_cfg(scene)
    if "calibration" not in cfg:
        n = scene["name"]
        if "size" not in cfg:
            raise click.ClickException(
                f"Scene '{n}' has no hex map setup yet. Start with:\n"
                f'  foundry hexmap init --scene "{n}" --size COLSxROWS')
        raise click.ClickException(
            f"Scene '{n}' is not calibrated yet. Drag the two anchor hexagons onto "
            f"their printed hexes, then run:\n  foundry hexmap calibrate --scene \"{n}\"")
    return cfg


def _drawing_base(docs: Documents, scene: dict, kind: str, hex_id: str) -> dict:
    data = {"author": docs.connection.user_id,
            "flags": {"world": {"hexmap": {"kind": kind, "hex": hex_id}}}}
    level = scene.get("initialLevel")
    if level:
        data["levels"] = [level]
    return data


def _boxed_drawing(docs: Documents, scene: dict, kind: str, hex_id: str, text: str,
                   x: float, y: float, style: dict, hidden: bool) -> dict:
    """Text in a filled box, visibly centred on (x, y).

    interface=True is Foundry's Drawing Role "Information": drawn in the
    interface group, above the fog of war, so labels and numbers stay
    readable in unexplored areas. `hidden` still keeps GM-only labels
    from players."""
    return (_drawing_base(docs, scene, kind, hex_id)
            | textbox.boxed_text(text, x, y, style)
            | {"hidden": hidden, "interface": True})


def _scene_update_cfg(docs: Documents, scene: dict, cfg: dict) -> None:
    docs.update("Scene", [{"_id": scene["_id"], "flags": {"world": {"hexmap": cfg}}}])


def init(docs: Documents, scene_name: str, size: tuple[int, int], shifted: str) -> list[dict]:
    """Place (or keep) the two anchor hexagons. Returns the anchors."""
    scene = find_scene(docs, scene_name)
    grid = scene["grid"]
    orientation = hexgrid.orientation_for(grid["type"])
    cols, rows = size
    wanted = [(1, 1), (cols, rows)]
    wanted_ids = [hexgrid.fmt_hex(c, r) for c, r in wanted]

    existing = {d["flags"]["world"]["hexmap"]["hex"]: d
                for d in drawings(scene, "anchor")}
    stale = [d["_id"] for h, d in existing.items() if h not in wanted_ids]
    if stale:
        docs.delete("Drawing", stale, parent=scenes.uuid(scene))

    w, h = hexgrid.hex_dims(grid["size"], orientation)
    rx, ry, rw, rh = hexgrid.scene_rect(scene["width"], scene["height"],
                                        scene.get("padding", 0), grid["size"], orientation)
    # Rough first guess: one hex in from the scene's top-left and bottom-right.
    guesses = {wanted_ids[0]: (rx + w, ry + h), wanted_ids[1]: (rx + rw - w, ry + rh - h)}
    new = []
    for hex_id in wanted_ids:
        if hex_id in existing:
            continue
        cx, cy = guesses[hex_id]
        new.append(_drawing_base(docs, scene, "anchor", hex_id) | {
            "x": round(cx - w / 2), "y": round(cy - h / 2),
            "shape": {"type": "p", "width": round(w), "height": round(h),
                      "points": hexgrid.hexagon_points(round(w), round(h), orientation)},
            "strokeWidth": 6, "strokeColor": "#ff00ff", "strokeAlpha": 1,
            "fillType": 0, "fillAlpha": 0,
            "text": f"ANCHOR\n{hex_id}", "fontSize": 36, "textColor": "#ff00ff",
            "textAlpha": 1, "hidden": True,
        })
    if new:
        docs.create("Drawing", new, parent=scenes.uuid(scene))

    cfg = dict(_hexmap_cfg(scene))
    cfg.update({"size": [cols, rows], "shifted": shifted})
    _scene_update_cfg(docs, scene, cfg)
    scene = find_scene(docs, scene_name)
    return drawings(scene, "anchor")


def calibrate(docs: Documents, scene_name: str, label_pos: str | None = None) -> dict:
    scene = find_scene(docs, scene_name)
    cfg = dict(_hexmap_cfg(scene))
    if "size" not in cfg:
        raise click.ClickException(
            f"Scene '{scene_name}' has no anchors yet. Start with:\n"
            f'  foundry hexmap init --scene "{scene_name}" --size COLSxROWS')
    cols, rows = cfg["size"]
    anchor_ids = [hexgrid.fmt_hex(1, 1), hexgrid.fmt_hex(cols, rows)]
    anchors = {d["flags"]["world"]["hexmap"]["hex"]: d
               for d in drawings(scene, "anchor")}
    missing = [h for h in anchor_ids if h not in anchors]
    if missing:
        raise click.ClickException(
            f"Anchor(s) {', '.join(missing)} not found on '{scene_name}' (deleted?). "
            f"Recreate them with:\n  foundry hexmap init --scene \"{scene_name}\" "
            f"--size {cols}x{rows}")

    def centre(d):
        return d["x"] + d["shape"]["width"] / 2, d["y"] + d["shape"]["height"] / 2

    grid = scene["grid"]
    orientation = hexgrid.orientation_for(grid["type"])
    a, b = (anchors[h] for h in anchor_ids)
    cal = hexgrid.calibrate((1, 1), centre(a), (cols, rows), centre(b),
                            orientation, cfg["shifted"])
    exp_col, exp_row = hexgrid.expected_steps(grid["size"], orientation)
    warnings = []
    for what, got, exp in (("column", cal["col_step"], exp_col),
                           ("row", cal["row_step"], exp_row)):
        if abs(got - exp) / exp > 0.03:
            warnings.append(
                f"{what} step is {got:.1f}px but the scene grid implies {exp:.1f}px. "
                "An anchor may be on the wrong hex, or the grid size doesn't match the map.")
    cfg["calibration"] = cal
    cfg["label_pos"] = label_pos or cfg.get("label_pos", "bottom")
    _scene_update_cfg(docs, scene, cfg)
    return {"calibration": cal, "expected": {"col_step": exp_col, "row_step": exp_row},
            "label_pos": cfg["label_pos"], "warnings": warnings}


def finish(docs: Documents, scene_name: str) -> int:
    """Remove the anchors once the scene is calibrated. Returns how many went.

    Refuses on an uncalibrated scene: the anchors are what calibrate reads."""
    scene = find_scene(docs, scene_name)
    _require_calibration(docs, scene)
    ids = [d["_id"] for d in drawings(scene, "anchor")]
    if ids:
        docs.delete("Drawing", ids, parent=scenes.uuid(scene))
    return len(ids)


# Fog of war for a hexcrawl, with the Hexploration module: it swaps the sight
# polygon of every token on a scene for the hex the token stands in (range 0)
# or that hex and its neighbours (range 1). It takes over a scene whose
# flags.hexploration.enabled is set and whose grid is hexagonal.
_FOG_SHARED = 2          # CONST.FOG_EXPLORATION_MODES: 0 off, 1 per user, 2 shared
_OBSERVER = 2            # ownership level that lets a player see through a token
_PLAYER_ROLES = (1, 2)   # CONST.USER_ROLES: player, trusted player


def _module_active(docs: Documents, module_id: str) -> bool:
    for s in docs.get("Setting"):
        if s.get("key") == "core.moduleConfiguration":
            return bool(json.loads(s["value"]).get(module_id))
    return False


def _blind_players(docs: Documents, token: dict) -> list[str] | None:
    """Players who cannot see through the token; None if it has no actor."""
    actor = next((a for a in docs.get("Actor") if a["_id"] == token.get("actorId")), None)
    if actor is None:
        return None
    ownership = dict(actor.get("ownership", {}))
    if not token.get("actorLink"):   # an unlinked token may override its actor's
        ownership |= (token.get("delta") or {}).get("ownership") or {}
    default = ownership.get("default", 0)

    def level(user_id):
        own = ownership.get(user_id, -1)
        return default if own == -1 else own

    return [u["name"] for u in docs.get("User")
            if u.get("role") in _PLAYER_ROLES and level(u["_id"]) < _OBSERVER]


def fog(docs: Documents, scene_name: str, token_name: str | None,
        range_: int | None) -> list[str]:
    """Set the scene (and the party token) up so the token reveals the map
    hex by hex. Returns warnings about what it cannot set itself."""
    scene = find_scene(docs, scene_name)
    hexploration = {"enabled": True} | ({"range": range_} if range_ is not None else {})
    docs.update("Scene", [{"_id": scene["_id"], "tokenVision": True,
                           "fog": {"mode": _FOG_SHARED},
                           "flags": {"hexploration": hexploration}}])
    warnings = []
    if not _module_active(docs, "hexploration"):
        warnings.append("The Hexploration module is not active in this world: switch it "
                        "on in Manage Modules, or the fog reveals by sight, not by hex.")
    if token_name is None:
        return warnings
    token = lookup.one(scene.get("tokens", []), token_name, "token",
                       where=f" on scene '{scene['name']}'")
    docs.update("Token", [{"_id": token["_id"], "sight": {"enabled": True}}],
                parent=scenes.uuid(scene))
    blind = _blind_players(docs, token)
    if blind is None:
        warnings.append(f"Token '{token['name']}' has no actor, so only the GM sees "
                        "through it. Use a token made from the party's actor.")
    elif blind:
        warnings.append(f"Not able to see through '{token['name']}': {', '.join(blind)}. "
                        "Give them Observer or Owner on its actor (right-click the actor "
                        "> Ownership).")
    return warnings


def numbers(docs: Documents, scene_name: str, remove: bool = False) -> int:
    """Replace the hex-number layer (or just remove it). Returns hexes drawn.

    Numbers aren't secret: they're visible to players too, and each user
    switches them on or off with the homebrew module's toolbar toggle."""
    scene = find_scene(docs, scene_name)
    old = [d["_id"] for d in drawings(scene, "number")]
    if old:
        docs.delete("Drawing", old, parent=scenes.uuid(scene))
    if remove:
        return 0
    cfg = _require_calibration(docs, scene)
    cal, (cols, rows) = cfg["calibration"], cfg["size"]
    data = []
    for c in range(1, cols + 1):
        for r in range(1, rows + 1):
            x, y = hexgrid.number_point(cal, c, r)
            hex_id = hexgrid.fmt_hex(c, r)
            data.append(_boxed_drawing(docs, scene, "number", hex_id, hex_id, x, y,
                                            textbox.NUMBER_STYLE, hidden=False))
    docs.create("Drawing", data, parent=scenes.uuid(scene))
    return len(data)


def label(docs: Documents, scene_name: str, hex_str: str, text: str | None,
                 public: bool | None, pos: str | None) -> dict:
    scene = find_scene(docs, scene_name)
    cfg = _require_calibration(docs, scene)
    try:
        col, row = hexgrid.parse_hex(hex_str, tuple(cfg["size"]))
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    hex_id = hexgrid.fmt_hex(col, row)
    existing = [d for d in drawings(scene, "label")
                if d["flags"]["world"]["hexmap"]["hex"] == hex_id]
    cal = cfg["calibration"]

    if existing:
        d = existing[0]
        # interface: labels made before it was the default get moved above the fog.
        update: dict = {"_id": d["_id"], "interface": True}
        if public is not None:
            update["hidden"] = not public
        if text is not None or pos is not None:
            # Re-box around the label's current centre (which may have been
            # dragged by hand), or around the requested position.
            x, y = (hexgrid.label_point(cal, col, row, pos) if pos is not None
                    else textbox.box_centre(d))
            box = textbox.boxed_text(text if text is not None else d.get("text", ""),
                                      x, y, textbox.LABEL_STYLE)
            update |= {k: box[k] for k in ("x", "y", "shape", "text")}
        docs.update("Drawing", [update], parent=scenes.uuid(scene))
        return d | update | {"_hex": hex_id, "_created": False}

    if text is None:
        raise click.ClickException(
            f"Hex {hex_id} has no label yet; give its text, e.g.\n"
            f'  foundry hexmap label {hex_id} "POI name" --scene "{scene_name}"')
    x, y = hexgrid.label_point(cal, col, row, pos or cfg["label_pos"])
    data = _boxed_drawing(docs, scene, "label", hex_id, text, x, y,
                               textbox.LABEL_STYLE, hidden=not public)
    [label] = docs.create("Drawing", [data], parent=scenes.uuid(scene))
    return label | {"_hex": hex_id, "_created": True}


def list_(docs: Documents, scene_name: str) -> list[dict]:
    scene = find_scene(docs, scene_name)
    labels = drawings(scene, "label")
    return sorted(({"hex": d["flags"]["world"]["hexmap"]["hex"], "text": d.get("text", ""),
                    "hidden": d.get("hidden", False), "id": d["_id"]} for d in labels),
                  key=lambda l: l["hex"])


def unlabel(docs: Documents, scene_name: str, hex_str: str) -> bool:
    scene = find_scene(docs, scene_name)
    try:
        hex_id = hexgrid.fmt_hex(*hexgrid.parse_hex(hex_str))
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    ids = [d["_id"] for d in drawings(scene, "label")
           if d["flags"]["world"]["hexmap"]["hex"] == hex_id]
    if not ids:
        return False
    docs.delete("Drawing", ids, parent=scenes.uuid(scene))
    return True


_HEXMAP_HELP = """\
  Hex numbers are CCRR: column then row, both from 01, as printed on the
  map. 0816 = column 08, row 16; "816" means the same.

  One-time setup per scene:

  1. foundry hexmap init --scene Landel --size 10x17
       Places two magenta anchor hexagons (GM-only) for the corner
       hexes 0101 and 1017. --size is the map's columns x rows.
  2. In Foundry, drag each anchor until its outline sits exactly on
       the printed hex with that number. Move only; don't resize.
       If the scene's grid is aligned to the map, the anchor snaps
       onto the hex for you.
  3. foundry hexmap calibrate --scene Landel
       Reads the anchors and stores the grid on the scene.
  4. foundry hexmap numbers --scene Landel
       Puts a number tag in the top of every hex. Check they all sit
       in their hexes; if not, drag the anchors, calibrate, and run
       numbers again (it replaces the old ones).
       Numbers are visible to players too. Remove them with --remove.
  5. foundry hexmap finish --scene Landel
       Removes the anchors once you're happy with the numbers. The
       grid stays stored; to calibrate again, start over with init.
  6. foundry hexmap fog --scene Landel --token Party
       For a hexcrawl: the party token reveals the map hex by hex as
       it moves (needs the Hexploration module). --dry-run checks.

  Labels (one per hex; new labels start hidden from players):

    foundry hexmap label 0816 "Wormden Keep" --scene Landel
    foundry hexmap label 0816 --public --scene Landel     (reveal)
    foundry hexmap label 0816 --hidden --scene Landel     (hide again)
    foundry hexmap unlabel 0816 --scene Landel
    foundry hexmap list --scene Landel

  Labels are ordinary Foundry Drawings: you can also drag them and
  hide/reveal them by hand (right-click > eye). The CLI never moves a
  label or changes its visibility unless you ask it to. Changing a
  label's text resizes its box around where the label is now.

  Labels and numbers use Drawing Role "Information", so they show
  through fog of war. Labels made by older versions are switched over
  the next time hexmap label updates them; re-running it with the
  label's current text is enough. Re-run numbers to replace old tags.

  Optional companion module "Foundry CLI Companion", in module/ of
  this repository: adds "Name labels" and "Hex labels" (the numbers)
  toggles to the Tokens toolbar, so each user can show or hide them on
  their own screen. Keys: L for name labels, H for hex labels. Each
  user's choice is remembered in their browser; both start switched
  off. Without the module, labels always show.
"""


_scene_opt = click.option("--scene", "scene_name", required=True,
                          help="Scene name, exactly as in Foundry's sidebar, or its id.")


@click.group("hexmap", cls=WorkflowGroup, epilog=_HEXMAP_HELP)
def group():
    """Put labels on a hex map scene (POI names, GM-only or public)."""


@group.command("init")
@_scene_opt
@click.option("--size", required=True, metavar="COLSxROWS",
              help="Columns x rows of the printed map, e.g. 10x17.")
@click.option("--shifted", type=click.Choice(["even", "odd"]), default="even",
              show_default=True,
              help="Which rows (pointy-top hexes) or columns (flat-top) sit half a hex "
                   "over on the printed map: even = 02, 04, ...; odd = 01, 03, ....")
@write_command
def init_cmd(docs: Documents, scene_name: str, size: str, shifted: str):
    """Place the two anchor hexagons used for calibration.

    \b
    Example:
      foundry hexmap init --scene Landel --size 10x17
    Safe to re-run: anchors you already dragged stay where they are.
    Then drag the anchors onto their printed hexes and run calibrate.
    """
    try:
        cols_rows = hexgrid.parse_size(size)
    except ValueError as e:
        raise click.BadParameter(str(e), param_hint="--size") from None
    anchors = init(docs, scene_name, cols_rows, shifted)
    hexes = sorted(d["flags"]["world"]["hexmap"]["hex"] for d in anchors)
    return (f"Anchors on '{scene_name}': {', '.join(hexes)} (GM-only, magenta).\n"
            "Next: in Foundry, drag each anchor so its outline sits exactly on the\n"
            "printed hex with that number, then run:\n"
            f'  foundry hexmap calibrate --scene "{scene_name}"')


@group.command("calibrate")
@_scene_opt
@click.option("--label-pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Where labels sit within a hex (default: bottom, or the previous choice).")
@write_command
def calibrate_cmd(docs: Documents, scene_name: str, label_pos: str | None):
    """Read the anchors and store the hex grid on the scene.

    \b
    Example:
      foundry hexmap calibrate --scene Landel
    Re-run any time after moving the anchors. Existing labels and
    numbers are not moved; re-run numbers, and re-place a label with:
    hexmap label HEX --pos bottom
    """
    r = calibrate(docs, scene_name, label_pos)
    for w in r["warnings"]:
        click.echo(f"WARNING: {w}", err=True)
    cal, exp = r["calibration"], r["expected"]
    return (f"Calibrated '{scene_name}': hex 0101 centre at "
            f"({cal['origin'][0]:.0f}, {cal['origin'][1]:.0f})\n"
            f"  column step {cal['col_step']:.1f}px (grid: {exp['col_step']:.1f})\n"
            f"  row step    {cal['row_step']:.1f}px (grid: {exp['row_step']:.1f})\n"
            f"  labels at   {r['label_pos']}\n"
            f'Check it: foundry hexmap numbers --scene "{scene_name}"')


@group.command("finish")
@_scene_opt
@write_command
def finish_cmd(docs: Documents, scene_name: str):
    """Remove the two anchor hexagons after calibrating.

    \b
    Example:
      foundry hexmap finish --scene Landel
    The calibration stays on the scene; numbers and labels keep working.
    Fails if the scene isn't calibrated yet. To calibrate again later,
    run init to place new anchors.
    """
    if finish(docs, scene_name):
        return ("Anchors removed; the calibration stays. To calibrate again:\n"
                f'  foundry hexmap init --scene "{scene_name}" --size COLSxROWS')


@group.command("fog")
@_scene_opt
@click.option("--token", "token_name",
              help="The party token on the scene, by name or id: its sight is switched "
                   "on and its actor checked for player access.")
@click.option("--range", "range_", type=click.IntRange(0, 1),
              help="Hexes revealed around the token: 0 its own hex, 1 also the six "
                   "around it. Omit to keep the scene's current range.")
@write_command
def fog_cmd(docs: Documents, scene_name: str, token_name: str | None, range_: int | None):
    """Set a scene up for a hexcrawl: fog of war cleared hex by hex.

    \b
    Example:
      foundry hexmap fog --scene Landel --token Party --range 1
      foundry hexmap fog --scene Landel --token Party --dry-run   (check only)
    Sets token vision on, fog exploration shared by all players, the
    Hexploration module on for the scene (with --range), and the
    token's sight on. Leaves the token's sight range alone: 0 is fine.
    Warns, without changing them, when the module is not active or a
    player cannot see through the token's actor.
    """
    warnings = fog(docs, scene_name, token_name, range_)
    if warnings:
        return "\n".join(f"WARNING: {w}" for w in warnings)


@group.command("numbers")
@_scene_opt
@click.option("--remove", is_flag=True, help="Remove the numbers instead of drawing them.")
@write_command
def numbers_cmd(docs: Documents, scene_name: str, remove: bool):
    """Put a number tag in the top of every hex (visible to everyone).

    \b
    Examples:
      foundry hexmap numbers --scene Landel           draw (replaces old ones)
      foundry hexmap numbers --scene Landel --remove  remove them
    Also the check after calibrating. Labels are never touched.
    """
    numbers(docs, scene_name, remove)
    if not remove:
        return ("Numbers are visible to players. Remove them with:\n"
                f'  foundry hexmap numbers --scene "{scene_name}" --remove')


@group.command("label")
@click.argument("hex_id", metavar="HEX", cls=Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@click.argument("text", required=False, cls=Arg,
                help="Label text. Omit to change only visibility (--public/--hidden) or --pos.")
@_scene_opt
@click.option("--public/--hidden", "public", default=None,
              help="Show the label to players, or hide it (new labels start hidden).")
@click.option("--pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Re-place the label within its hex (default: the scene's label position).")
@write_command
def label_cmd(docs: Documents, hex_id: str, text: str | None, scene_name: str,
                     public: bool | None, pos: str | None):
    """Create or update the label on one hex (one label per hex).

    \b
    Examples:
      foundry hexmap label 0816 "Wormden Keep" --scene Landel   (new, GM-only)
      foundry hexmap label 0816 --public --scene Landel         (reveal)
      foundry hexmap label 1015 "Wormden" --scene Landel        (another hex)
    Changing the text keeps the label's position and visibility.
    Returns the changes and the label's state (fields as in hexmap list).
    """
    if text is None and public is None and pos is None:
        raise click.UsageError("Give TEXT, --public/--hidden, or --pos")
    d = label(docs, scene_name, hex_id, text, public, pos)
    return {"hex": d["_hex"], "text": d.get("text", ""), "hidden": d.get("hidden", False),
            "id": d["_id"]}


@group.command("unlabel")
@click.argument("hex_id", metavar="HEX", cls=Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@_scene_opt
@write_command
def unlabel_cmd(docs: Documents, hex_id: str, scene_name: str):
    """Remove the label from one hex. Fails if the hex has no label.

    \b
    Example:
      foundry hexmap unlabel 0816 --scene Landel
    """
    if not unlabel(docs, scene_name, hex_id):
        raise click.ClickException(f"No label on hex {hex_id} in '{scene_name}'")


@group.command("list")
@_scene_opt
@read_command()
def list_cmd(docs: Documents, scene_name: str):
    """List the labels on a scene, with who can see them.

    Fields: hex, text, hidden (true = GM only), id (the Drawing's id).
    """
    return list_(docs, scene_name)
