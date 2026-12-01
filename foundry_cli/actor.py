"""Actors: list them, and show what feeds a Shadowdark character's attack rolls."""

import click

from foundry_cli import lookup
from foundry_cli.commands import read_command
from foundry_cli.documents import Documents
from foundry_cli.systems.shadowdark.actor import attack_inputs, attack_table


def list_(docs: Documents) -> list[dict]:
    return docs.get("Actor")


def show(docs: Documents, name: str | None = None) -> list[dict]:
    """Attack-relevant inputs per Player actor (Shadowdark). Raw values, no math."""
    actors = list_(docs)
    if name is not None:
        actors = [lookup.one(actors, name, "actor",
                             describe=lambda a: f"type {a.get('type')}, {lookup.modified(a)}")]
    else:
        actors = [a for a in actors if a.get("type") == "Player"]
    return [attack_inputs(a) for a in sorted(actors, key=lambda a: a["name"])]


def _actor_summary(a: dict) -> dict:
    return {"id": a["_id"], "name": a["name"], "type": a.get("type"),
            "folder": a.get("folder")}


@click.group("actor")
def group():
    """Read actors."""


@group.command("list")
@read_command(_actor_summary)
def list_cmd(docs: Documents):
    """List all actors.

    Fields: id, name, type (e.g. Player, NPC), folder (id or null).
    """
    return list_(docs)


@group.command("show")
@click.option("--name", default=None,
              help="Actor name, exact, or its id. Omit for every actor of type Player.")
@read_command(layout=attack_table)
def show_cmd(docs: Documents, name: str | None):
    """Show what feeds a Shadowdark character's attack rolls.

    Per actor: name, type, level, abilities (base score and the modifier
    computed from it), weapons (type, range, equipped, attack bonuses) and
    every effect whose key touches roll.*, bonuses.*attack* or an ability
    score, with its source item and flags for disabled and not transferred.
    Values are as stored: ability scores are before effects, and effect
    formulas are not evaluated.
    """
    return show(docs, name)
