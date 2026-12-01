"""Compendium: read raw documents from compendium packs."""

import click

from foundry_cli.commands import _Arg, _read_command
from foundry_cli.documents import Documents


def get(docs: Documents, uuid: str) -> dict:
    """Fetch one raw document by compendium UUID, e.g.
    Compendium.shadowdark.properties.Item.jq0m0lGb7QOCSJXL"""
    parts = uuid.split(".")
    if len(parts) != 5 or parts[0] != "Compendium":
        raise click.ClickException(
            f"Not a compendium UUID: '{uuid}'. "
            "Expected Compendium.<package>.<pack>.<Type>.<id>")
    _, package, pack_name, doc_type, doc_id = parts
    pack = f"{package}.{pack_name}"
    try:
        found = docs.get(doc_type, {"_id": doc_id}, pack=pack)
    except click.ClickException as e:
        # Foundry reports an unknown pack as a JS TypeError on packData.
        if "packData" in e.message:
            raise click.ClickException(f"Compendium pack '{pack}' not found") from None
        raise
    if not found:
        raise click.ClickException(f"Document '{doc_id}' not found in compendium '{pack}'")
    return found[0]


@click.group("compendium")
def group():
    """Read compendium documents."""


@group.command("get")
@click.argument("uuid", cls=_Arg,
                help="Compendium UUID, e.g. Compendium.shadowdark.properties.Item.jq0m0lGb7QOCSJXL")
@_read_command()
def get_cmd(docs: Documents, uuid: str):
    """Print one raw compendium document, embedded effects included.

    Compendium UUIDs appear in actor data where items link to their source.
    """
    return get(docs, uuid)
