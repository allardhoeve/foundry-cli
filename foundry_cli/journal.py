"""Journals, their categories and their pages."""

from pathlib import Path

import click

from foundry_cli import lookup
from foundry_cli.commands import read_command, write_command
from foundry_cli.documents import LEVELS, Documents

# What players may do, as words (see LEVELS), to Foundry ownership levels.
# Journals are top-level documents and cannot inherit; pages can.
_LEVEL = {word: level for level, word in LEVELS.items()}
PAGE_LEVELS = list(_LEVEL)
JOURNAL_LEVELS = [w for w in PAGE_LEVELS if w != "inherit"]
_SORT_STEP = 100000


def _describe_journal(docs: Documents):
    def describe(j: dict) -> str:
        folders = {f["_id"]: f["name"] for f in docs.get("Folder", {"type": "JournalEntry"})}
        folder = f"folder '{folders.get(j.get('folder'), j.get('folder'))}'" \
            if j.get("folder") else "no folder"
        return (f"{folder}, {len(j.get('pages', []))} pages, players {_players(j)}, "
                f"{lookup.modified(j)}")
    return describe


def _find_journal(docs: Documents, name: str) -> dict | None:
    return lookup.find(list_(docs), name, "journal", describe=_describe_journal(docs))


def _journal(docs: Documents, name: str) -> dict:
    return lookup.one(list_(docs), name, "journal", describe=_describe_journal(docs))


def _describe_page(j: dict):
    cats = {c["_id"]: c["name"] for c in j.get("categories", [])}

    def describe(p: dict) -> str:
        cat = f"category '{cats[p['category']]}'" if p.get("category") in cats else "no category"
        return (f"{cat}, level {p.get('title', {}).get('level', 1)}, "
                f"{lookup.modified(p)}, {lookup.snippet(p.get('text', {}).get('content'))}")
    return describe


def _describe_category(j: dict):
    def describe(c: dict) -> str:
        n = sum(p.get("category") == c["_id"] for p in j.get("pages", []))
        return f"{n} pages, {lookup.modified(c)}"
    return describe


def _in(j: dict) -> str:
    return f" in journal '{j['name']}'"


def _find_page(j: dict, title: str, pages: list | None = None) -> dict | None:
    pages = j.get("pages", []) if pages is None else pages
    return lookup.find(pages, title, "page", where=_in(j), describe=_describe_page(j))


def _page(j: dict, title: str) -> dict:
    return lookup.one(j.get("pages", []), title, "page", where=_in(j),
                      describe=_describe_page(j))


def _find_category(j: dict, name: str) -> dict | None:
    return lookup.find(j.get("categories", []), name, "category", where=_in(j),
                       describe=_describe_category(j))


def _check_rename(j: dict, page: dict | None, title: str, new: str) -> None:
    """Fail unless the page exists and no other page of the journal has the new title."""
    if page is None:
        raise click.ClickException(
            f"Page '{title}' not found{_in(j)}; a rename never creates a page. "
            f"See the titles with:\n  foundry journal page list --journal \"{j['name']}\"")
    taken = [p["_id"] for p in j.get("pages", [])
             if p["name"] == new and p["_id"] != page["_id"]]
    if taken:
        fix = (f'foundry journal page upsert --journal "{j["name"]}" --title {taken[0]}'
               ' --rename "OTHER TITLE"')
        raise click.ClickException(
            f"Page title '{new}' is already taken{_in(j)} (id {', '.join(taken)}). "
            f"Rename that page first:\n  {fix}")


def _find_or_create_folder(docs: Documents, name: str) -> str:
    """The folder with this name (case-insensitive) or id; created if neither."""
    folder = lookup.find(docs.get("Folder", {"type": "JournalEntry"}), name, "folder",
                         same=lambda a, b: a.lower() == b.lower())
    if folder is None:
        folder = docs.create("Folder", [{"name": name, "type": "JournalEntry"}])[0]
    return folder["_id"]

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

    existing = _find_journal(docs, title)
    if existing:
        return docs.update("JournalEntry", [{"_id": existing["_id"], **data}])[0]
    data.setdefault("ownership", {"default": _LEVEL["none"]})
    return docs.create("JournalEntry", [{"name": title, **data}])[0]


def delete(docs: Documents, title: str) -> bool:
    j = _find_journal(docs, title)
    if j is None:
        return False
    docs.delete("JournalEntry", [j["_id"]])
    return True

# ── Category ──────────────────────────────────────────────────────────────


def category_list(docs: Documents, journal_name: str) -> list:
    return _journal(docs, journal_name).get("categories", [])


def category_upsert(docs: Documents, journal_name: str, name: str) -> dict:
    j = _journal(docs, journal_name)
    cat = _find_category(j, name)
    if cat is not None:
        return cat
    return docs.create("JournalEntryCategory", [{"name": name}],
                       parent=f"JournalEntry.{j['_id']}")[0]


def category_delete(docs: Documents, journal_name: str, name: str) -> bool:
    j = _journal(docs, journal_name)
    cat = _find_category(j, name)
    if cat is None:
        return False
    docs.delete("JournalEntryCategory", [cat["_id"]],
                parent=f"JournalEntry.{j['_id']}")
    return True

# ── Page ──────────────────────────────────────────────────────────────────


def page_list(docs: Documents, journal_name: str) -> list:
    j = _journal(docs, journal_name)
    cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
    pages = j.get("pages", [])
    for p in pages:
        p["_category_name"] = cat_map.get(p.get("category"), "")
    return pages


def page_show(docs: Documents, journal_name: str, title: str) -> dict:
    j = _journal(docs, journal_name)
    page = _page(j, title)
    cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
    return page | {"_category_name": cat_map.get(page.get("category"), "")}


def page_upsert(docs: Documents, journal_name: str, title: str, *,
                content: str | None = None, category: str | None = None,
                level: int | None = None, players: str | None = None,
                before: str | None = None, after: str | None = None,
                rename: str | None = None) -> dict:
    """Create a text page, or update the fields given on an existing one.

    None leaves a field as it is; a new page gets level 1, players inherit,
    no category and the last place in its category. category="" takes the
    page out of its category. A new page needs content. rename sets the name
    of an existing page, keeping its id; it never creates one.
    """
    j = _journal(docs, journal_name)
    parent_uuid = f"JournalEntry.{j['_id']}"
    pages = j.get("pages", [])
    existing = _find_page(j, title)

    data: dict = {}
    if category == "":
        data["category"] = None
    elif category is not None:
        cat = _find_category(j, category)
        if cat is None:
            cmd = (f'foundry journal category upsert'
                   f' --journal "{journal_name}" --name "{category}"')
            raise click.ClickException(
                f"Category '{category}' not found. Create it first:\n  {cmd}")
        data["category"] = cat["_id"]
    if content is not None:
        data["text"] = {"content": content, "format": 1}
    if level is not None:
        data["title"] = {"level": level}
    if players is not None:
        data["ownership"] = {"default": _LEVEL[players]}
    if rename is not None:
        _check_rename(j, existing, title, rename)
        data["name"] = rename

    if existing is None:
        if content is None:
            raise click.ClickException(
                f"Page '{title}' does not exist yet; give its content to create it")
        data = {"name": title, "type": "text", "category": None,
                "ownership": {"default": _LEVEL["inherit"]}} | data
        data["title"] = {"show": True, "level": level or 1}
    category_id = data["category"] if "category" in data else existing.get("category")

    # Sort order among the other pages of the page's category.
    self_id = existing["_id"] if existing else None
    others = sorted((p for p in pages
                     if p.get("category") == category_id and p["_id"] != self_id),
                    key=lambda p: p.get("sort", 0))
    sort_updates: list[dict] = []
    ref = before or after
    if ref is not None:
        ref_page = _find_page(j, ref, others)
        if ref_page is None:
            raise click.ClickException(f"Reference page '{ref}' not found in category")
        n = others.index(ref_page) + (1 if after else 0)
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
    j = _journal(docs, journal_name)
    parent_uuid = f"JournalEntry.{j['_id']}"
    found = {t: _find_page(j, t) for t in titles}
    missing = [t for t, p in found.items() if p is None]
    if missing:
        raise click.ClickException(f"Pages not found: {', '.join(missing)}")
    updates = [
        {"_id": found[t]["_id"], "sort": (i + 1) * _SORT_STEP}
        for i, t in enumerate(titles)
    ]
    docs.update("JournalEntryPage", updates, parent=parent_uuid)
    return len(updates)


def page_delete(docs: Documents, journal_name: str, title: str) -> bool:
    j = _journal(docs, journal_name)
    p = _find_page(j, title)
    if p is None:
        return False
    docs.delete("JournalEntryPage", [p["_id"]],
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
                            help="Journal name, exact (case-sensitive), or its id.")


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


def _not_blank(value: str | None, message: str) -> None:
    if value is not None and not value.strip():
        raise click.UsageError(message)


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
@click.option("--title", required=True,
              help="Journal name, exact (case-sensitive), or the id of an existing one.")
@click.option("--folder", default=None,
              help="Journal folder name (case-insensitive) or id; created if absent. "
                   "Omit to leave the folder as is.")
@_players_opts(JOURNAL_LEVELS, "A new journal gets none.",
               "none (hidden), limited, observer (can read), owner (can edit)")
@write_command
def upsert_cmd(docs: Documents, title: str, folder: str | None,
               players: str | None, public_alias: bool):
    """Create a journal entry, or change what players may do and its folder.

    Options left out keep their current value, so a re-run never undoes
    a change made in Foundry. A page's own --players overrides the journal's.
    Several journals with this name: fails with their ids; give one instead.
    Returns the changes and the resulting state (fields as in journal list).
    """
    return _journal_summary(upsert(docs, title, folder=folder,
                                   players=_given_players(players, public_alias)))


@group.command("delete")
@click.option("--title", required=True,
              help="Journal name, exact (case-sensitive), or its id.")
@write_command
def delete_cmd(docs: Documents, title: str):
    """Delete one journal, with all its pages.

    No confirmation: use --dry-run to see what would go. Fails if none
    matches, or if several have this name (then give the id).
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
@click.option("--name", required=True,
              help="Category name, exact (case-sensitive), or the id of an existing one.")
@write_command
def category_upsert_cmd(docs: Documents, journal_name: str, name: str):
    """Create a category; does nothing if one with this name exists.

    Returns the changes and the resulting state (fields as in category list).
    """
    return _category_summary(category_upsert(docs, journal_name, name))


@category.command("delete")
@_journal_opt
@click.option("--name", required=True,
              help="Category name, exact (case-sensitive), or its id.")
@write_command
def category_delete_cmd(docs: Documents, journal_name: str, name: str):
    """Delete one category of the journal.

    Its pages stay and list with no category. No confirmation: use
    --dry-run to see what would go. Fails if none matches, or if several
    have this name (then give the id).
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
@click.option("--title", required=True,
              help="Page title, exact (case-sensitive), or its id.")
@read_command(lambda p: _page_summary(p) | {"content": p.get("text", {}).get("content")})
def page_show_cmd(docs: Documents, journal_name: str, title: str):
    """Print one page: the page list fields plus its HTML content.

    Fails if no page matches, or if several have this title (then give the id).
    """
    return page_show(docs, journal_name, title)


@page.command("upsert")
@_journal_opt
@click.option("--title", required=True,
              help="Page title, exact (case-sensitive), or the id of an existing page.")
@click.option("--content", default=None, help="The page's HTML; replaces what is there.")
@click.option("--content-file", type=click.Path(exists=True), default=None,
              help="Path to an HTML file on the machine running foundry; "
                   "replaces what is there.")
@click.option("--category", "category_name", default=None,
              help="Name or id of an existing category; moves the page there.")
@click.option("--no-category", is_flag=True, help="Take the page out of its category.")
@click.option("--level", default=None, type=click.IntRange(1, 6),
              help="Indentation in the page list, 1 = top level.")
@_players_opts(PAGE_LEVELS, "A new page gets inherit.",
               "inherit (follow the journal), none (hidden), limited, "
               "observer (can read), owner (can edit)")
@click.option("--before", default=None, metavar="TITLE",
              help="Place the page before this page (title or id) of its category.")
@click.option("--after", default=None, metavar="TITLE",
              help="Place the page after this page (title or id) of its category.")
@click.option("--rename", default=None, metavar="NEW",
              help="New title for the existing page found by --title; keeps its id, "
                   "so links to it keep working.")
@write_command
def page_upsert_cmd(docs: Documents, journal_name: str, title: str,
                    content: str | None, content_file: str | None,
                    category_name: str | None, no_category: bool, level: int | None,
                    players: str | None, public_alias: bool,
                    before: str | None, after: str | None, rename: str | None):
    """Create a text page, or change the fields given on an existing page.

    \b
    Options left out keep their current value, so a re-run never undoes a
    change made in Foundry: give only what should change. A new page needs
    content and gets level 1, players inherit, no category (unless given)
    and the last place in its category.
    At most one of --content or --content-file; empty content is refused.
    --category must exist already (journal category upsert creates it).
    --before/--after renumber the sort order of all pages in the category.
    --rename gives an existing page a new title and keeps its id, so
    @UUID links to it keep working; it fails if the page does not exist
    or another page of the journal has the new title.
    A title, category or page that several have fails with their ids;
    give the id instead.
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
    _not_blank(content, "Content is empty; a page is never blanked by accident")
    _not_blank(rename, "--rename is empty; give the new title")
    players = _given_players(players, public_alias)
    given = (content, category_name, level, players, before, after, rename)
    if all(v is None for v in given) and not no_category:
        raise click.UsageError("Nothing to change: give --content or an option to set")

    return _page_summary(page_upsert(
        docs, journal_name, title, content=content,
        category="" if no_category else category_name, level=level, players=players,
        before=before, after=after, rename=rename))


@page.command("delete")
@_journal_opt
@click.option("--title", required=True,
              help="Page title, exact (case-sensitive), or its id.")
@write_command
def page_delete_cmd(docs: Documents, journal_name: str, title: str):
    """Delete one page of the journal.

    No confirmation: use --dry-run to see what would go. Fails if none
    matches, or if several have this title (then give the id).
    """
    if not page_delete(docs, journal_name, title):
        raise click.ClickException(f"Not found: {title}")


@page.command("reorder")
@_journal_opt
@click.option("--title", "titles", required=True, multiple=True,
              help="Page title or id; repeat in the new order.")
@write_command
def page_reorder_cmd(docs: Documents, journal_name: str, titles: tuple[str, ...]):
    """Set the page sort order.

    \b
    Example:
      foundry journal page reorder --journal Lore --title Intro --title Towns
    Gives the listed pages sort values 100000, 200000, ... in that order.
    Pages not listed keep their sort value. Fails if a title is not found,
    or if several pages have it (then give the id).
    """
    page_reorder(docs, journal_name, list(titles))
