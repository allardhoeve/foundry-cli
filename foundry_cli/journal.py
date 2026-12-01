"""Journals, their categories and their pages."""

from pathlib import Path

import click

from foundry_cli.commands import read_command, write_command
from foundry_cli.documents import LEVELS, Documents


# What players may do, as words (see LEVELS), to Foundry ownership levels.
# Journals are top-level documents and cannot inherit; pages can.
_LEVEL = {word: level for level, word in LEVELS.items()}
PAGE_LEVELS = list(_LEVEL)
JOURNAL_LEVELS = [w for w in PAGE_LEVELS if w != "inherit"]
_SORT_STEP = 100000


def _find_journal(docs: Documents, name: str) -> dict:
    for j in docs.get("JournalEntry"):
        if j["name"] == name:
            return j
    raise click.ClickException(f"Journal '{name}' not found")


def _find_or_create_folder(docs: Documents, name: str) -> str:
    for f in docs.get("Folder", {"type": "JournalEntry"}):
        if f["name"].lower() == name.lower():
            return f["_id"]
    return docs.create("Folder", [{"name": name, "type": "JournalEntry"}])[0]["_id"]

# ── Journal ───────────────────────────────────────────────────────────────


def list_(docs: Documents) -> list:
    return docs.get("JournalEntry")


def upsert(docs: Documents, title: str, folder: str | None = None,
           players: str | None = None) -> dict:
    """Create a journal (players none unless given), or update the fields given.
    Omitted fields (None) are left as they are."""
    folder_id = _find_or_create_folder(docs, folder) if folder else None
    data: dict = {}
    if players is not None:
        data["ownership"] = {"default": _LEVEL[players]}
    if folder_id is not None:
        data["folder"] = folder_id

    existing = [j for j in list_(docs) if j["name"] == title]
    if existing:
        return docs.update("JournalEntry", [{"_id": existing[0]["_id"], **data}])[0]
    data.setdefault("ownership", {"default": _LEVEL["none"]})
    return docs.create("JournalEntry", [{"name": title, **data}])[0]


def delete(docs: Documents, title: str) -> bool:
    matches = [j for j in list_(docs) if j["name"] == title]
    if not matches:
        return False
    docs.delete("JournalEntry", [j["_id"] for j in matches])
    return True

# ── Category ──────────────────────────────────────────────────────────────


def category_list(docs: Documents, journal_name: str) -> list:
    return _find_journal(docs, journal_name).get("categories", [])


def category_upsert(docs: Documents, journal_name: str, name: str) -> dict:
    j = _find_journal(docs, journal_name)
    for cat in j.get("categories", []):
        if cat["name"] == name:
            return cat
    return docs.create("JournalEntryCategory", [{"name": name}],
                       parent=f"JournalEntry.{j['_id']}")[0]


def category_delete(docs: Documents, journal_name: str, name: str) -> bool:
    j = _find_journal(docs, journal_name)
    matches = [c for c in j.get("categories", []) if c["name"] == name]
    if not matches:
        return False
    docs.delete("JournalEntryCategory", [c["_id"] for c in matches],
                parent=f"JournalEntry.{j['_id']}")
    return True

# ── Page ──────────────────────────────────────────────────────────────────


def page_list(docs: Documents, journal_name: str) -> list:
    j = _find_journal(docs, journal_name)
    cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
    pages = j.get("pages", [])
    for p in pages:
        p["_category_name"] = cat_map.get(p.get("category"), "")
    return pages


def page_show(docs: Documents, journal_name: str, title: str) -> dict:
    pages = page_list(docs, journal_name)
    matches = [p for p in pages if p["name"] == title]
    if not matches:
        raise click.ClickException(f"Page '{title}' not found in journal '{journal_name}'")
    if len(matches) > 1:
        ids = ", ".join(p["_id"] for p in matches)
        raise click.ClickException(
            f"{len(matches)} pages are named '{title}' in '{journal_name}' ({ids}); "
            "rename one so the name is unique")
    return matches[0]


def page_upsert(docs: Documents, journal_name: str, title: str, *,
                content: str | None = None, category: str | None = None,
                level: int | None = None, players: str | None = None,
                before: str | None = None, after: str | None = None) -> dict:
    """Create a text page, or update the fields given on an existing one.

    None leaves a field as it is; a new page gets level 1, players inherit,
    no category and the last place in its category. category="" takes the
    page out of its category. A new page needs content.
    """
    j = _find_journal(docs, journal_name)
    parent_uuid = f"JournalEntry.{j['_id']}"
    pages = j.get("pages", [])
    existing = next((p for p in pages if p["name"] == title), None)

    data: dict = {}
    if category == "":
        data["category"] = None
    elif category is not None:
        matched = [c for c in j.get("categories", []) if c["name"] == category]
        if not matched:
            cmd = (f'foundry journal category upsert'
                   f' --journal "{journal_name}" --name "{category}"')
            raise click.ClickException(
                f"Category '{category}' not found. Create it first:\n  {cmd}")
        data["category"] = matched[0]["_id"]
    if content is not None:
        data["text"] = {"content": content, "format": 1}
    if level is not None:
        data["title"] = {"level": level}
    if players is not None:
        data["ownership"] = {"default": _LEVEL[players]}

    if existing is None:
        if content is None:
            raise click.ClickException(
                f"Page '{title}' does not exist yet; give its content to create it")
        data = {"name": title, "type": "text", "category": None,
                "ownership": {"default": _LEVEL["inherit"]}} | data
        data["title"] = {"show": True, "level": level or 1}
    category_id = data["category"] if "category" in data else existing.get("category")

    # Sort order among the other pages of the page's category.
    others = sorted((p for p in pages
                     if p.get("category") == category_id and p["name"] != title),
                    key=lambda p: p.get("sort", 0))
    sort_updates: list[dict] = []
    ref = before or after
    if ref is not None:
        names = [p["name"] for p in others]
        if ref not in names:
            raise click.ClickException(f"Reference page '{ref}' not found in category")
        n = names.index(ref) + (1 if after else 0)
        ordered = others[:n] + [None] + others[n:]
        for i, p in enumerate(ordered):
            sort_val = (i + 1) * _SORT_STEP
            if p is None:
                data["sort"] = sort_val
            else:
                sort_updates.append({"_id": p["_id"], "sort": sort_val})
    elif existing is None:
        data["sort"] = max((p.get("sort", 0) for p in others), default=0) + _SORT_STEP

    if existing is not None:
        [page] = docs.update("JournalEntryPage", [{"_id": existing["_id"], **data}],
                             parent=parent_uuid)
    else:
        [page] = docs.create("JournalEntryPage", [data], parent=parent_uuid)

    if sort_updates:
        docs.update("JournalEntryPage", sort_updates, parent=parent_uuid)

    page = dict(page)
    cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
    page["_category_name"] = cat_map.get(page.get("category"), "")
    return page


def page_reorder(docs: Documents, journal_name: str, titles: list[str]) -> int:
    j = _find_journal(docs, journal_name)
    parent_uuid = f"JournalEntry.{j['_id']}"
    by_name = {p["name"]: p for p in j.get("pages", [])}
    missing = [t for t in titles if t not in by_name]
    if missing:
        raise click.ClickException(f"Pages not found: {', '.join(missing)}")
    updates = [
        {"_id": by_name[t]["_id"], "sort": (i + 1) * 100000}
        for i, t in enumerate(titles)
    ]
    docs.update("JournalEntryPage", updates, parent=parent_uuid)
    return len(updates)


def page_delete(docs: Documents, journal_name: str, title: str) -> bool:
    j = _find_journal(docs, journal_name)
    matches = [p for p in j.get("pages", []) if p["name"] == title]
    if not matches:
        return False
    docs.delete("JournalEntryPage", [p["_id"] for p in matches],
                parent=f"JournalEntry.{j['_id']}")
    return True


# ── Compact JSON ───────────────────────────────────────────────────────────────
# Reads print one summary per document; --full prints the raw Foundry
# documents (large: page HTML, actor items, _stats).

def _players(doc: dict) -> str | None:
    """Default (all players) ownership as a word; per-user grants are ignored."""
    level = doc.get("ownership", {}).get("default")
    return LEVELS.get(level, level)


def _journal_summary(j: dict) -> dict:
    return {"id": j["_id"], "name": j["name"], "folder": j.get("folder"),
            "players": _players(j), "pages": len(j.get("pages", [])),
            "categories": len(j.get("categories", []))}


def _category_summary(c: dict) -> dict:
    return {"id": c["_id"], "name": c["name"], "sort": c.get("sort")}


def _page_summary(p: dict) -> dict:
    return {"id": p["_id"], "name": p["name"], "type": p.get("type"),
            "category": p.get("_category_name") or None,
            "level": p.get("title", {}).get("level"), "players": _players(p),
            "sort": p.get("sort")}


_journal_opt = click.option("--journal", "journal_name", required=True,
                            help="Journal name, exact (case-sensitive).")


def _players_opts(choices: list[str], new: str, meaning: str):
    """--players LEVEL, and --public, a shorthand for people (not an MCP parameter)."""
    def decorate(f):
        f = click.option("--public", "public_alias", is_flag=True,
                         help="Short for --players observer.")(f)
        return click.option(
            "--players", type=click.Choice(choices), default=None,
            help=f"What players may do: {meaning}. {new} "
                 "Omit to leave it as is.")(f)
    return decorate


def _given_players(players: str | None, public_alias: bool) -> str | None:
    if public_alias and players not in (None, "observer"):
        raise click.UsageError("--public is short for --players observer; give one of them")
    return "observer" if public_alias else players


@click.group("journal")
def group():
    """Journal entries, their categories and their pages."""


# ── journal list / upsert / delete ────────────────────────────────────────────

@group.command("list")
@read_command(_journal_summary)
def list_cmd(docs: Documents):
    """List all journal entries.

    Fields: id, name, folder (id or null), players (what players may do:
    none, limited, observer, owner), pages and categories (counts).
    """
    return list_(docs)


@group.command("upsert")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@click.option("--folder", default=None,
              help="Journal folder name (case-insensitive); created if absent. "
                   "Omit to leave the folder as is.")
@_players_opts(JOURNAL_LEVELS, "A new journal gets none.",
               "none (hidden), limited, observer (can read), owner (can edit)")
@write_command
def upsert_cmd(docs: Documents, title: str, folder: str | None,
               players: str | None, public_alias: bool):
    """Create a journal entry, or change what players may do and its folder.

    Options left out keep their current value, so a re-run never undoes
    a change made in Foundry. A page's own --players overrides the journal's.
    If several journals have this name, the first one is updated.
    Returns the changes and the resulting state (fields as in journal list).
    """
    return _journal_summary(upsert(docs, title, folder=folder,
                                   players=_given_players(players, public_alias)))


@group.command("delete")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@write_command
def delete_cmd(docs: Documents, title: str):
    """Delete every journal with this name, with all their pages.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not delete(docs, title):
        raise click.ClickException(f"Not found: {title}")


# ── journal category ──────────────────────────────────────────────────────────

@group.group()
def category():
    """Named groups of pages within a journal."""


@category.command("list")
@_journal_opt
@read_command(_category_summary)
def category_list_cmd(docs: Documents, journal_name: str):
    """List categories in a journal.

    Fields: id, name, sort.
    """
    return category_list(docs, journal_name)


@category.command("upsert")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@write_command
def category_upsert_cmd(docs: Documents, journal_name: str, name: str):
    """Create a category; does nothing if one with this name exists.

    Returns the changes and the resulting state (fields as in category list).
    """
    return _category_summary(category_upsert(docs, journal_name, name))


@category.command("delete")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@write_command
def category_delete_cmd(docs: Documents, journal_name: str, name: str):
    """Delete every category with this name in the journal.

    Its pages stay and list with no category. No confirmation: use
    --dry-run to see what would go. Fails if none matches.
    """
    if not category_delete(docs, journal_name, name):
        raise click.ClickException(f"Not found: {name}")


# ── journal page ──────────────────────────────────────────────────────────────

@group.group()
def page():
    """Content pages within a journal."""


@page.command("list")
@_journal_opt
@read_command(_page_summary)
def page_list_cmd(docs: Documents, journal_name: str):
    """List pages in a journal.

    Fields: id, name, type, category (name or null), level (1-6), players
    (what players may do: inherit = follows the journal, none, limited,
    observer, owner), sort. Read one page's content with page show.
    """
    return page_list(docs, journal_name)


@page.command("show")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@read_command(lambda p: _page_summary(p) | {"content": p.get("text", {}).get("content")})
def page_show_cmd(docs: Documents, journal_name: str, title: str):
    """Print one page: the page list fields plus its HTML content.

    Fails if no page or several pages have this title.
    """
    return page_show(docs, journal_name, title)


@page.command("upsert")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@click.option("--content", default=None, help="The page's HTML; replaces what is there.")
@click.option("--content-file", type=click.Path(exists=True), default=None,
              help="Path to an HTML file on the machine running foundry; "
                   "replaces what is there.")
@click.option("--category", "category_name", default=None,
              help="Name of an existing category; moves the page there.")
@click.option("--no-category", is_flag=True, help="Take the page out of its category.")
@click.option("--level", default=None, type=click.IntRange(1, 6),
              help="Indentation in the page list, 1 = top level.")
@_players_opts(PAGE_LEVELS, "A new page gets inherit.",
               "inherit (follow the journal), none (hidden), limited, "
               "observer (can read), owner (can edit)")
@click.option("--before", default=None, metavar="TITLE",
              help="Place the page before this page of its category.")
@click.option("--after", default=None, metavar="TITLE",
              help="Place the page after this page of its category.")
@write_command
def page_upsert_cmd(docs: Documents, journal_name: str, title: str,
                    content: str | None, content_file: str | None,
                    category_name: str | None, no_category: bool, level: int | None,
                    players: str | None, public_alias: bool,
                    before: str | None, after: str | None):
    """Create a text page, or change the fields given on an existing page.

    \b
    Options left out keep their current value, so a re-run never undoes a
    change made in Foundry: give only what should change. A new page needs
    content and gets level 1, players inherit, no category (unless given)
    and the last place in its category.
    At most one of --content or --content-file; empty content is refused.
    --category must exist already (journal category upsert creates it).
    --before/--after renumber the sort order of all pages in the category.
    If several pages have this title, the first one is updated.
    Returns the changes and the resulting state (fields as in page list).
    """
    if before and after:
        raise click.UsageError("Use --before or --after, not both")
    if category_name is not None and no_category:
        raise click.UsageError("Use --category or --no-category, not both")
    if content is not None and content_file is not None:
        raise click.UsageError("Give one of --content or --content-file, not both")
    if content_file:
        content = Path(content_file).read_text()
    if content is not None and not content.strip():
        raise click.UsageError("Content is empty; a page is never blanked by accident")
    players = _given_players(players, public_alias)
    if (content, category_name, level, players, before, after) == (None,) * 6 and not no_category:
        raise click.UsageError("Nothing to change: give --content or an option to set")

    return _page_summary(page_upsert(
        docs, journal_name, title, content=content,
        category="" if no_category else category_name, level=level, players=players,
        before=before, after=after))


@page.command("delete")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@write_command
def page_delete_cmd(docs: Documents, journal_name: str, title: str):
    """Delete every page with this title in the journal.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not page_delete(docs, journal_name, title):
        raise click.ClickException(f"Not found: {title}")


@page.command("reorder")
@_journal_opt
@click.option("--title", "titles", required=True, multiple=True,
              help="Page title; repeat in the new order.")
@write_command
def page_reorder_cmd(docs: Documents, journal_name: str, titles: tuple[str, ...]):
    """Set the page sort order.

    \b
    Example:
      foundry journal page reorder --journal Lore --title Intro --title Towns
    Gives the listed pages sort values 100000, 200000, ... in that order.
    Pages not listed keep their sort value. Fails if a title is not found.
    """
    page_reorder(docs, journal_name, list(titles))
