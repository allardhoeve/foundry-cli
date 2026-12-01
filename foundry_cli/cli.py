"""The click command tree."""

from pathlib import Path

import click

import hexgrid
from foundry_cli.client import FoundryClient
from foundry_cli.commands import _Arg, _read_command, _WorkflowGroup, _write_command
from foundry_cli.documents import _ACCESS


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


# ── Compact JSON ───────────────────────────────────────────────────────────────
# Reads print one summary per document; --full prints the raw Foundry
# documents (large: page HTML, actor items, _stats).

def _access(doc: dict) -> str | None:
    """Default (all players) ownership as a word; per-user grants are ignored."""
    level = doc.get("ownership", {}).get("default")
    return _ACCESS.get(level, level)


def _actor_summary(a: dict) -> dict:
    return {"id": a["_id"], "name": a["name"], "type": a.get("type"),
            "folder": a.get("folder")}


def _journal_summary(j: dict) -> dict:
    return {"id": j["_id"], "name": j["name"], "folder": j.get("folder"),
            "access": _access(j), "pages": len(j.get("pages", [])),
            "categories": len(j.get("categories", []))}


def _category_summary(c: dict) -> dict:
    return {"id": c["_id"], "name": c["name"], "sort": c.get("sort")}


def _page_summary(p: dict) -> dict:
    return {"id": p["_id"], "name": p["name"], "type": p.get("type"),
            "category": p.get("_category_name") or None,
            "level": p.get("title", {}).get("level"), "access": _access(p),
            "sort": p.get("sort")}


class _VerbatimEpilog(click.Group):
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Commands:\n")
            formatter.write(self.epilog)


_journal_opt = click.option("--journal", "journal_name", required=True,
                            help="Journal name, exact (case-sensitive).")


@click.group(cls=_VerbatimEpilog, epilog=_COMMAND_TREE)
def cli():
    """Foundry VTT CLI — manage world content via Socket.io."""


@cli.group()
def actor():
    """Read actors."""


@actor.command("list")
@_read_command(_actor_summary)
def actor_list(client: FoundryClient):
    """List all actors.

    Fields: id, name, type (e.g. Player, NPC), folder (id or null).
    """
    return client.get_actors()


def _attack_table(rows: list[dict]) -> list[str]:
    """actor show for people: one block per actor."""
    lines = []
    for r in rows:
        lines.append(f"== {r['name']}  (level {r['level']})")
        lines.append("  abilities: " + "  ".join(
            f"{k.upper()} {v['value']} ({v['mod']:+d})" for k, v in r["abilities"].items()))
        lines.append("  weapons:")
        for w in r["weapons"]:
            kind = f"{w['type']}/{w['range']}"
            lines.append(f"    {w['name']:<28} {kind:<14} equipped={w['equipped']}  "
                         f"{w['bonuses'] or ''}".rstrip())
        if not r["weapons"]:
            lines.append("    (none)")
        lines.append("  effects touching roll.* / bonuses.*attack* / abilities:")
        for e in r["effects"]:
            src = "(actor)" if e["sourceType"] == "Actor" else f"{e['source']} [{e['sourceType']}]"
            lines.append(f"    {src:<44} {e['effect']:<32} {e['key']} {e['type']} {e['value']}"
                         + ("  [DISABLED]" if e["disabled"] else "")
                         + ("  [NOT TRANSFERRED]" if not e["transfer"] else ""))
        if not r["effects"]:
            lines.append("    (none)")
        lines.append("")
    return lines or ["(no player actors)"]


@actor.command("show")
@click.option("--name", default=None,
              help="Actor name, exact. Omit for every actor of type Player.")
@_read_command(layout=_attack_table)
def actor_show(client: FoundryClient, name: str | None):
    """Show what feeds a Shadowdark character's attack rolls.

    Per actor: name, type, level, abilities (base score and the modifier
    computed from it), weapons (type, range, equipped, attack bonuses) and
    every effect whose key touches roll.*, bonuses.*attack* or an ability
    score, with its source item and flags for disabled and not transferred.
    Values are as stored: ability scores are before effects, and effect
    formulas are not evaluated.
    """
    return client.actor_show(name)


@cli.group()
def compendium():
    """Read compendium documents."""


@compendium.command("get")
@click.argument("uuid", cls=_Arg,
                help="Compendium UUID, e.g. Compendium.shadowdark.properties.Item.jq0m0lGb7QOCSJXL")
@_read_command()
def compendium_get(client: FoundryClient, uuid: str):
    """Print one raw compendium document, embedded effects included.

    Compendium UUIDs appear in actor data where items link to their source.
    """
    return client.compendium_get(uuid)


@cli.group()
def journal():
    """Journal entries, their categories and their pages."""


# ── journal list / upsert / delete ────────────────────────────────────────────

@journal.command("list")
@_read_command(_journal_summary)
def journal_list(client: FoundryClient):
    """List all journal entries.

    Fields: id, name, folder (id or null), access (players' default:
    none, limited, observer, owner), pages and categories (counts).
    """
    return client.get_journals()


@journal.command("upsert")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@click.option("--folder", default=None,
              help="Journal folder name (case-insensitive); created if absent. "
                   "Omit to leave the folder as is.")
@click.option("--public", is_flag=True,
              help="Players can see the journal (observer). Without it the journal "
                   "is set to private (none), even if it was public.")
@_write_command
def journal_upsert_cmd(client: FoundryClient, title: str, folder: str | None, public: bool):
    """Create a journal entry, or update its access and folder.

    If several journals have this name, the first one is updated.
    Returns the changes and the resulting state (fields as in journal list).
    """
    return _journal_summary(client.journal_upsert(title, folder=folder, public=public))


@journal.command("delete")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@_write_command
def journal_delete_cmd(client: FoundryClient, title: str):
    """Delete every journal with this name, with all their pages.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not client.journal_delete(title):
        raise click.ClickException(f"Not found: {title}")


# ── journal category ──────────────────────────────────────────────────────────

@journal.group()
def category():
    """Named groups of pages within a journal."""


@category.command("list")
@_journal_opt
@_read_command(_category_summary)
def category_list(client: FoundryClient, journal_name: str):
    """List categories in a journal.

    Fields: id, name, sort.
    """
    return client.category_list(journal_name)


@category.command("upsert")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
def category_upsert_cmd(client: FoundryClient, journal_name: str, name: str):
    """Create a category; does nothing if one with this name exists.

    Returns the changes and the resulting state (fields as in category list).
    """
    return _category_summary(client.category_upsert(journal_name, name))


@category.command("delete")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
def category_delete_cmd(client: FoundryClient, journal_name: str, name: str):
    """Delete every category with this name in the journal.

    Its pages stay and list with no category. No confirmation: use
    --dry-run to see what would go. Fails if none matches.
    """
    if not client.category_delete(journal_name, name):
        raise click.ClickException(f"Not found: {name}")


# ── journal page ──────────────────────────────────────────────────────────────

@journal.group()
def page():
    """Content pages within a journal."""


@page.command("list")
@_journal_opt
@_read_command(_page_summary)
def page_list(client: FoundryClient, journal_name: str):
    """List pages in a journal.

    Fields: id, name, type, category (name or null), level (1-6), access
    (players' default: inherit = follows the journal, none, limited,
    observer, owner), sort. Read one page's content with page show.
    """
    return client.page_list(journal_name)


@page.command("show")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_read_command(lambda p: _page_summary(p) | {"content": p.get("text", {}).get("content")})
def page_show_cmd(client: FoundryClient, journal_name: str, title: str):
    """Print one page: the page list fields plus its HTML content.

    Fails if no page or several pages have this title.
    """
    return client.page_show(journal_name, title)


@page.command("upsert")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@click.option("--category", "category_name", default=None,
              help="Name of an existing category; moves the page there. "
                   "Omit to leave the category as is.")
@click.option("--level", default=1, type=click.IntRange(1, 6), show_default=True,
              help="Indentation in the page list, 1 = top level. Always set: "
                   "leaving it out sets 1.")
@click.option("--public", is_flag=True,
              help="Players can see the page (observer). Without it the page "
                   "follows the journal's access (inherit), even if it was public.")
@click.option("--content", default=None, help="The page's HTML; replaces what is there.")
@click.option("--before", default=None, metavar="TITLE",
              help="Place the page before this page of the same category.")
@click.option("--after", default=None, metavar="TITLE",
              help="Place the page after this page of the same category.")
@click.option("--content-file", type=click.Path(exists=True), default=None,
              help="Path to an HTML file on the machine running foundry; "
                   "replaces what is there.")
@_write_command
def page_upsert_cmd(client: FoundryClient, journal_name: str, title: str,
                    category_name: str | None, level: int, public: bool,
                    before: str | None, after: str | None,
                    content: str | None, content_file: str | None):
    """Create a text page, or replace an existing page's content and settings.

    \b
    Give exactly one of --content or --content-file; empty content is refused.
    --category must exist already (journal category upsert creates it).
    --before/--after renumber the sort order of all pages in the category.
    If several pages have this title, the first one is updated.
    Returns the changes and the resulting state (fields as in page list).
    """
    if before and after:
        raise click.UsageError("Use --before or --after, not both")
    if (content is None) == (content_file is None):
        raise click.UsageError("Give exactly one of --content or --content-file")
    if content_file:
        content = Path(content_file).read_text()
    if not content.strip():
        raise click.UsageError("Content is empty; a page is never blanked by accident")

    return _page_summary(client.page_upsert(journal_name, title, category_name, level,
                                            public, content, before=before, after=after))


@page.command("delete")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_write_command
def page_delete_cmd(client: FoundryClient, journal_name: str, title: str):
    """Delete every page with this title in the journal.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not client.page_delete(journal_name, title):
        raise click.ClickException(f"Not found: {title}")


@page.command("reorder")
@_journal_opt
@click.option("--title", "titles", required=True, multiple=True,
              help="Page title; repeat in the new order.")
@_write_command
def page_reorder_cmd(client: FoundryClient, journal_name: str, titles: tuple[str, ...]):
    """Set the page sort order.

    \b
    Example:
      foundry journal page reorder --journal Lore --title Intro --title Towns
    Gives the listed pages sort values 100000, 200000, ... in that order.
    Pages not listed keep their sort value. Fails if a title is not found.
    """
    client.page_reorder(journal_name, list(titles))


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

