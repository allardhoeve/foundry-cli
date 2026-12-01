"""Finding one document by name or id: never guess (docs/decisions/0002).

A value is tried as a name first. One match is the document. Several fail
with the candidates, so the caller can give the id instead. No match by
name tries the value as an id.
"""

import re
from datetime import UTC, datetime

import click


def find(candidates: list[dict], value: str, kind: str, *, where: str = "",
         describe=None, same=None) -> dict | None:
    """The document named value, or else the one whose id is value; None if
    neither. kind ("journal", "page", ...) and where (" in journal 'Lore'")
    word the error; describe(doc) -> str tells candidates apart (default:
    when it was last modified); same(a, b) compares names (default: exact)."""
    same = same or (lambda a, b: a == b)
    named = [d for d in candidates if same(d.get("name"), value)]
    if len(named) > 1:
        describe = describe or modified
        width = max(len(d["_id"]) for d in named)
        lines = "\n".join(f"  {d['_id']:<{width}}  {describe(d)}" for d in named)
        raise click.ClickException(
            f"{len(named)} {kind}s are named '{value}'{where}:\n{lines}\n"
            f"Repeat the command with the id of the one you mean in place of the name.")
    if named:
        return named[0]
    return next((d for d in candidates if d["_id"] == value), None)


def one(candidates: list[dict], value: str, kind: str, *, where: str = "",
        describe=None) -> dict:
    """As find, but fails when nothing matches."""
    found = find(candidates, value, kind, where=where, describe=describe)
    if found is None:
        raise click.ClickException(f"{kind.capitalize()} '{value}' not found{where}")
    return found


def modified(doc: dict) -> str:
    ms = doc.get("_stats", {}).get("modifiedTime")
    if not ms:
        return "never modified"
    return "modified " + datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")


def snippet(html: str | None, length: int = 40) -> str:
    """The start of an HTML text, without tags, quoted."""
    text = " ".join(re.sub(r"<[^>]+>", " ", html or "").split())
    return f'"{text[:length]}…"' if len(text) > length else f'"{text}"'
