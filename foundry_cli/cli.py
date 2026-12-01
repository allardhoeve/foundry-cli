"""The click command tree."""

import click

import hexgrid
from foundry_cli import actor, compendium, journal
from foundry_cli.client import FoundryClient
from foundry_cli.commands import _Arg, _read_command, _WorkflowGroup, _write_command


_COMMAND_TREE = """\
  actor list  [--full]
  actor show  [--name NAME]

  compendium get UUID

  journal list    [--full]
  journal upsert  --title NAME  [--folder FOLDER]  [--public]
  journal delete  --title NAME

  journal category list    --journal NAME  [--full]
  journal category upsert  --journal NAME  --name NAME
  journal category delete  --journal NAME  --name NAME

  journal page list    --journal NAME  [--full]
  journal page upsert  --journal NAME  --title NAME
                       [--category NAME]  [--level 1-6]  [--public]
                       [--before TITLE | --after TITLE]
                       (--content HTML | --content-file PATH)
  journal page show    --journal NAME  --title NAME  [--full]
  journal page reorder --journal NAME  --title NAME [--title NAME ...]
  journal page delete  --journal NAME  --title NAME

  hexmap init      --scene NAME  --size COLSxROWS  [--shifted even|odd]
  hexmap calibrate --scene NAME  [--label-pos top|center|bottom]
  hexmap numbers   --scene NAME  [--remove]
  hexmap label     HEX [TEXT]  --scene NAME  [--public | --hidden]  [--pos POS]
  hexmap unlabel   HEX  --scene NAME
  hexmap list      --scene NAME

  Output is JSON; --format table (or FOUNDRY_FORMAT=table) is for people.
  Every write command takes --dry-run: print what would change, write nothing.
"""


class _VerbatimEpilog(click.Group):
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Commands:\n")
            formatter.write(self.epilog)


@click.group(cls=_VerbatimEpilog, epilog=_COMMAND_TREE)
def cli():
    """Foundry VTT CLI — manage world content via Socket.io."""


# ── hexmap ────────────────────────────────────────────────────────────────────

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
                          help="Scene name, exactly as in Foundry's sidebar.")


@cli.group(cls=_WorkflowGroup, epilog=_HEXMAP_HELP)
def hexmap():
    """Put labels on a hex map scene (POI names, GM-only or public)."""


@hexmap.command("init")
@_scene_opt
@click.option("--size", required=True, metavar="COLSxROWS",
              help="Columns x rows of the printed map, e.g. 10x17.")
@click.option("--shifted", type=click.Choice(["even", "odd"]), default="even",
              show_default=True,
              help="Which rows (pointy-top hexes) or columns (flat-top) sit half a hex "
                   "over on the printed map: even = 02, 04, ...; odd = 01, 03, ....")
@_write_command
def hexmap_init_cmd(client: FoundryClient, scene_name: str, size: str, shifted: str):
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
    anchors = client.hexmap_init(scene_name, cols_rows, shifted)
    hexes = sorted(d["flags"]["world"]["hexmap"]["hex"] for d in anchors)
    return (f"Anchors on '{scene_name}': {', '.join(hexes)} (GM-only, magenta).\n"
            "Next: in Foundry, drag each anchor so its outline sits exactly on the\n"
            "printed hex with that number, then run:\n"
            f'  foundry hexmap calibrate --scene "{scene_name}"')


@hexmap.command("calibrate")
@_scene_opt
@click.option("--label-pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Where labels sit within a hex (default: bottom, or the previous choice).")
@_write_command
def hexmap_calibrate_cmd(client: FoundryClient, scene_name: str, label_pos: str | None):
    """Read the anchors and store the hex grid on the scene.

    \b
    Example:
      foundry hexmap calibrate --scene Landel
    Re-run any time after moving the anchors. Existing labels and
    numbers are not moved; re-run numbers, and re-place a label with:
    hexmap label HEX --pos bottom
    """
    r = client.hexmap_calibrate(scene_name, label_pos)
    for w in r["warnings"]:
        click.echo(f"WARNING: {w}", err=True)
    cal, exp = r["calibration"], r["expected"]
    return (f"Calibrated '{scene_name}': hex 0101 centre at "
            f"({cal['origin'][0]:.0f}, {cal['origin'][1]:.0f})\n"
            f"  column step {cal['col_step']:.1f}px (grid: {exp['col_step']:.1f})\n"
            f"  row step    {cal['row_step']:.1f}px (grid: {exp['row_step']:.1f})\n"
            f"  labels at   {r['label_pos']}\n"
            f'Check it: foundry hexmap numbers --scene "{scene_name}"')


@hexmap.command("numbers")
@_scene_opt
@click.option("--remove", is_flag=True, help="Remove the numbers instead of drawing them.")
@_write_command
def hexmap_numbers_cmd(client: FoundryClient, scene_name: str, remove: bool):
    """Put a number tag in the top of every hex (visible to everyone).

    \b
    Examples:
      foundry hexmap numbers --scene Landel           draw (replaces old ones)
      foundry hexmap numbers --scene Landel --remove  remove them
    Also the check after calibrating. Labels are never touched.
    """
    client.hexmap_numbers(scene_name, remove)
    if not remove:
        return ("Numbers are visible to players. Remove them with:\n"
                f'  foundry hexmap numbers --scene "{scene_name}" --remove')


@hexmap.command("label")
@click.argument("hex_id", metavar="HEX", cls=_Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@click.argument("text", required=False, cls=_Arg,
                help="Label text. Omit to change only visibility (--public/--hidden) or --pos.")
@_scene_opt
@click.option("--public/--hidden", "public", default=None,
              help="Show the label to players, or hide it (new labels start hidden).")
@click.option("--pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Re-place the label within its hex (default: the scene's label position).")
@_write_command
def hexmap_label_cmd(client: FoundryClient, hex_id: str, text: str | None, scene_name: str,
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
    d = client.hexmap_label(scene_name, hex_id, text, public, pos)
    return {"hex": d["_hex"], "text": d.get("text", ""), "hidden": d.get("hidden", False),
            "_id": d["_id"]}


@hexmap.command("unlabel")
@click.argument("hex_id", metavar="HEX", cls=_Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@_scene_opt
@_write_command
def hexmap_unlabel_cmd(client: FoundryClient, hex_id: str, scene_name: str):
    """Remove the label from one hex. Fails if the hex has no label.

    \b
    Example:
      foundry hexmap unlabel 0816 --scene Landel
    """
    if not client.hexmap_unlabel(scene_name, hex_id):
        raise click.ClickException(f"No label on hex {hex_id} in '{scene_name}'")


@hexmap.command("list")
@_scene_opt
@_read_command()
def hexmap_list_cmd(client: FoundryClient, scene_name: str):
    """List the labels on a scene, with who can see them.

    Fields: hex, text, hidden (true = GM only), _id (the Drawing's id).
    """
    return client.hexmap_list(scene_name)


cli.add_command(actor.group)
cli.add_command(compendium.group)
cli.add_command(journal.group)
