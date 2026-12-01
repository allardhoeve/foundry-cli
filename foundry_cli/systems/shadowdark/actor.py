"""Shadowdark actors: what feeds a character's attack rolls.

Pure functions over raw Foundry actor documents; nothing here talks to Foundry.
See docs/shadowdark-data-model.md for the data they read."""

import re


# Effect keys that can change a to-hit roll: attack/damage roll bonuses,
# item bonus blocks, and ability scores (which drive the modifier).
_ATTACK_KEY = re.compile(
    r"(^|\.)roll\.(melee|ranged|attack)\.|bonuses\..*attack|abilities\.\w+\.value",
    re.IGNORECASE,
)


def ability_mod(score: int) -> int:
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


def attack_inputs(actor: dict) -> dict:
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
            k: {"value": v["value"], "mod": ability_mod(v["value"])}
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


def attack_table(rows: list[dict]) -> list[str]:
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
