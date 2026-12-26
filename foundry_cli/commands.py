"""The CLI seam: decorators that give a command its Documents, --format,
--full and --dry-run, and the click classes the MCP server reads."""

import functools
import os
import sys

import click

from foundry_cli.connection import Connection, load_config
from foundry_cli.documents import Documents
from foundry_cli.render import RENDERERS

_full_opt = click.option("--full", is_flag=True,
                         help="Print the raw Foundry documents instead of the summary (large).")


def _rendered(f, layout=None):
    """Add --format and render what f returns. layout(data) -> lines replaces
    the table renderer's default look for this command."""
    @functools.wraps(f)
    def wrapper(*args, fmt: str, **kwargs):
        click.echo(RENDERERS[fmt](f(*args, **kwargs), layout))

    return click.option(
        "--format", "fmt", type=click.Choice(list(RENDERERS)),
        default=lambda: os.getenv("FOUNDRY_FORMAT")
        or ("table" if sys.stdout.isatty() else "json"),
        show_default="$FOUNDRY_FORMAT, else table in a terminal and json when piped",
        help="json for agents, table for people.")(wrapper)


def _with_documents(f, dry_run: bool, args, kwargs):
    docs = Documents(Connection(load_config()))   # connects on first use
    docs.dry_run = dry_run
    try:
        return docs, f(docs, *args, **kwargs)
    finally:
        docs.connection.disconnect()


def read_command(summary=None, layout=None):
    """Decorator for commands that read; put it right above the def.

    The command gets the Documents as its first argument and returns documents
    (a list, or one). The output is summary(doc) per document, or with
    --full (offered when there is a summary) the raw documents.
    """
    def deco(f):
        @functools.wraps(f)
        def wrapper(*args, full: bool = False, **kwargs):
            _, found = _with_documents(f, False, args, kwargs)
            if full or summary is None:
                return found
            return [summary(d) for d in found] if isinstance(found, list) else summary(found)

        command = _rendered(wrapper, layout)
        return _full_opt(command) if summary is not None else command
    return deco


def write_command(f):
    """Decorator for commands that write; put it right above the def.

    Adds --dry-run and calls the command with the Documents as its first argument.
    The output is {"dry_run", "changes": [change records], "state": what the
    command returned if a dict, "note": if a str}; state and note only on a
    real run. Commands never look at --dry-run: Documents sends no writes
    on a dry run.
    """
    @functools.wraps(f)
    def wrapper(*args, dry_run: bool, **kwargs):
        docs, result = _with_documents(f, dry_run, args, kwargs)
        out = {"dry_run": dry_run, "changes": docs.changes}
        if not dry_run and result:
            out["state" if isinstance(result, dict) else "note"] = result
        return out

    return click.option("--dry-run", is_flag=True,
                        help="Show what would change and write nothing.")(_rendered(wrapper))

class Arg(click.Argument):
    """A click argument with help text; the MCP server uses it as the
    parameter description (plain click arguments have none)."""
    def __init__(self, *args, help: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.help = help


class WorkflowGroup(click.Group):
    """A group whose epilog is a verbatim workflow description. The MCP server
    puts it in its instructions once and points each of the group's tools there."""
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Workflow:\n\n")
            formatter.write(self.epilog)

