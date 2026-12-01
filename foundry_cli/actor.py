"""Actors: list them, and show what feeds a Shadowdark character's attack rolls."""

import re

import click

from foundry_cli.commands import _read_command
from foundry_cli.documents import Documents


# ── Shadowdark attack inputs ───────────────────────────────────────────────────

# Effect keys that can change a to-hit roll: attack/damage roll bonuses,
# item bonus blocks, and ability scores (which drive the modifier).
_ATTACK_KEY = re.compile(
    r"(^|\.)roll\.(melee|ranged|attack)\.|bonuses\..*attack|abilities\.\w+\.value",
    re.IGNORECASE,
)


def _ability_mod(score: int) -> int:
    return max(-4, min(4, (score - 10) // 2))


def _effect_changes(effect: dict) -> list:
    # v14 stores changes under effect.system.changes; older data uses effect.changes.
    return effect.get("changes") or (effect.get("system") or {}).get("changes") or []


def _attack_effects(effects: list, source: str, source_type: str) -> list[dict]:
    rows = []
    for e in effects:
        for c in _effect_changes(e):
            if _ATTACK_KEY.search(c.get("key", "")):
                rows.append({
                    "source":     source,
                    "sourceType": source_type,
                    "effect":     e.get("name", ""),
                    "key":        c["key"],
                    "type":       c.get("type", c.get("mode")),
                    "value":      c.get("value"),
                    "disabled":   bool(e.get("disabled")),
                    # Item effects with transfer=false never reach the actor.
                    "transfer":   source_type == "Actor" or e.get("transfer", True) is not False,
                })
    return rows


def _attack_inputs(actor: dict) -> dict:
    s = actor.get("system", {})
    items = actor.get("items", [])
    effects = _attack_effects(actor.get("effects", []), actor["name"], "Actor")
    for i in items:
        effects += _attack_effects(i.get("effects", []), i["name"], i["type"])
    return {
        "name":  actor["name"],
        "type":  actor.get("type"),
        "level": (s.get("level") or {}).get("value"),
        "abilities": {
            k: {"value": v["value"], "mod": _ability_mod(v["value"])}
            for k, v in (s.get("abilities") or {}).items() if "value" in v
        },
        "weapons": [
            {
                "name":     i["name"],
                "type":     i["system"].get("type", ""),
                "range":    i["system"].get("range", ""),
                "equipped": bool(i["system"].get("equipped")),
                "bonuses":  {k: v for k, v in (i["system"].get("bonuses") or {}).items()
                             if "attack" in k.lower() and v},
            }
            for i in items if i["type"] == "Weapon"
        ],
        "effects": effects,
    }


def list_(docs: Documents) -> list[dict]:
    return docs.get("Actor")


def show(docs: Documents, name: str | None = None) -> list[dict]:
    """Attack-relevant inputs per Player actor (Shadowdark). Raw values, no math."""
    actors = list_(docs)
    if name is not None:
        actors = [a for a in actors if a["name"] == name]
        if not actors:
            raise click.ClickException(f"Actor '{name}' not found")
    else:
        actors = [a for a in actors if a.get("type") == "Player"]
    return [_attack_inputs(a) for a in sorted(actors, key=lambda a: a["name"])]


def _actor_summary(a: dict) -> dict:
    return {"id": a["_id"], "name": a["name"], "type": a.get("type"),
            "folder": a.get("folder")}


@click.group("actor")
def group():
    """Read actors."""


@group.command("list")
@_read_command(_actor_summary)
def list_cmd(docs: Documents):
    """List all actors.

    Fields: id, name, type (e.g. Player, NPC), folder (id or null).
    """
    return list_(docs)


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


@group.command("show")
@click.option("--name", default=None,
              help="Actor name, exact. Omit for every actor of type Player.")
@_read_command(layout=_attack_table)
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
