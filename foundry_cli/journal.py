"""Journals, their categories and their pages."""

from pathlib import Path

import click

from foundry_cli.commands import _read_command, _write_command
from foundry_cli.documents import ACCESS, Documents


# ── Foundry ownership constants ────────────────────────────────────────────────

_INHERIT  = -1
_NONE     = 0
_OBSERVER = 2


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


def upsert(docs: Documents, title: str, folder: str | None, public: bool) -> dict:
    folder_id = _find_or_create_folder(docs, folder) if folder else None
    ownership = {"default": _OBSERVER if public else _NONE}
    existing = [j for j in list_(docs) if j["name"] == title]

    if existing:
        update: dict = {"_id": existing[0]["_id"], "ownership": ownership}
        if folder_id is not None:
            update["folder"] = folder_id
        return docs.update("JournalEntry", [update])[0]

    data: dict = {"name": title, "ownership": ownership}
    if folder_id is not None:
        data["folder"] = folder_id
    return docs.create("JournalEntry", [data])[0]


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


def page_upsert(docs: Documents, journal_name: str, title: str, category_name: str | None,
                level: int, public: bool, content: str,
                index: int | None = None,
                before: str | None = None,
                after: str | None = None) -> dict:
    j = _find_journal(docs, journal_name)
    parent_uuid = f"JournalEntry.{j['_id']}"

    category_id = None
    if category_name:
        matched = [c for c in j.get("categories", []) if c["name"] == category_name]
        if not matched:
            cmd = (f'foundry journal category upsert'
                   f' --journal "{journal_name}" --name "{category_name}"')
            raise click.ClickException(
                f"Category '{category_name}' not found. Create it first:\n  {cmd}")
        category_id = matched[0]["_id"]

    page_data: dict = {
        "name": title,
        "type": "text",
        "title": {"show": True, "level": level},
        "text": {"content": content, "format": 1},
        "ownership": {"default": _OBSERVER if public else _INHERIT},
    }
    if category_id is not None:
        page_data["category"] = category_id

    if before is not None or after is not None:
        ref = before or after
        ref_pages = sorted(
            [p for p in j.get("pages", [])
             if p.get("category") == category_id and p["name"] != title],
            key=lambda p: p.get("sort", 0),
        )
        names = [p["name"] for p in ref_pages]
        if ref not in names:
            raise click.ClickException(f"Reference page '{ref}' not found in category")
        pos = names.index(ref)
        index = pos if before else pos + 1

    sort_updates: list[dict] = []
    if index is not None:
        cat_pages = sorted(
            [p for p in j.get("pages", []) if p.get("category") == category_id],
            key=lambda p: p.get("sort", 0),
        )
        cat_pages = [p for p in cat_pages if p["name"] != title]
        n = max(0, min(index, len(cat_pages)))
        ordered = cat_pages[:n] + [None] + cat_pages[n:]
        for i, p in enumerate(ordered):
            sort_val = (i + 1) * 100000
            if p is None:
                page_data["sort"] = sort_val
            else:
                sort_updates.append({"_id": p["_id"], "sort": sort_val})

    existing = [p for p in j.get("pages", []) if p["name"] == title]
    if existing:
        [page] = docs.update("JournalEntryPage", [{"_id": existing[0]["_id"], **page_data}],
                             parent=parent_uuid)
    else:
        [page] = docs.create("JournalEntryPage", [page_data], parent=parent_uuid)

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

def _access(doc: dict) -> str | None:
    """Default (all players) ownership as a word; per-user grants are ignored."""
    level = doc.get("ownership", {}).get("default")
    return ACCESS.get(level, level)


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


_journal_opt = click.option("--journal", "journal_name", required=True,
                            help="Journal name, exact (case-sensitive).")


@click.group("journal")
def group():
    """Journal entries, their categories and their pages."""


# ── journal list / upsert / delete ────────────────────────────────────────────

@group.command("list")
@_read_command(_journal_summary)
def list_cmd(docs: Documents):
    """List all journal entries.

    Fields: id, name, folder (id or null), access (players' default:
    none, limited, observer, owner), pages and categories (counts).
    """
    return list_(docs)


@group.command("upsert")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@click.option("--folder", default=None,
              help="Journal folder name (case-insensitive); created if absent. "
                   "Omit to leave the folder as is.")
@click.option("--public", is_flag=True,
              help="Players can see the journal (observer). Without it the journal "
                   "is set to private (none), even if it was public.")
@_write_command
def upsert_cmd(docs: Documents, title: str, folder: str | None, public: bool):
    """Create a journal entry, or update its access and folder.

    If several journals have this name, the first one is updated.
    Returns the changes and the resulting state (fields as in journal list).
    """
    return _journal_summary(upsert(docs, title, folder=folder, public=public))


@group.command("delete")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@_write_command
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
@_read_command(_category_summary)
def category_list_cmd(docs: Documents, journal_name: str):
    """List categories in a journal.

    Fields: id, name, sort.
    """
    return category_list(docs, journal_name)


@category.command("upsert")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
def category_upsert_cmd(docs: Documents, journal_name: str, name: str):
    """Create a category; does nothing if one with this name exists.

    Returns the changes and the resulting state (fields as in category list).
    """
    return _category_summary(category_upsert(docs, journal_name, name))


@category.command("delete")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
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
@_read_command(_page_summary)
def page_list_cmd(docs: Documents, journal_name: str):
    """List pages in a journal.

    Fields: id, name, type, category (name or null), level (1-6), access
    (players' default: inherit = follows the journal, none, limited,
    observer, owner), sort. Read one page's content with page show.
    """
    return page_list(docs, journal_name)


@page.command("show")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_read_command(lambda p: _page_summary(p) | {"content": p.get("text", {}).get("content")})
def page_show_cmd(docs: Documents, journal_name: str, title: str):
    """Print one page: the page list fields plus its HTML content.

    Fails if no page or several pages have this title.
    """
    return page_show(docs, journal_name, title)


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
def page_upsert_cmd(docs: Documents, journal_name: str, title: str,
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

    return _page_summary(page_upsert(docs, journal_name, title, category_name, level,
                                            public, content, before=before, after=after))


@page.command("delete")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_write_command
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
@_write_command
def page_reorder_cmd(docs: Documents, journal_name: str, titles: tuple[str, ...]):
    """Set the page sort order.

    \b
    Example:
      foundry journal page reorder --journal Lore --title Intro --title Towns
    Gives the listed pages sort values 100000, 200000, ... in that order.
    Pages not listed keep their sort value. Fails if a title is not found.
    """
    page_reorder(docs, journal_name, list(titles))
