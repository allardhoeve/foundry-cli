"""Renderers: json for agents, table for people."""

import json

import click

# ── Output ────────────────────────────────────────────────────────────────────
# Commands return data; a renderer decides how it looks (as in Django REST
# framework). json is for agents, table for people. The default follows
# stdout: table in a terminal, json when piped; FOUNDRY_FORMAT overrides.

def _cell(v) -> str:
    if v is None:
        return ""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _columns(rows: list[dict]) -> list[str]:
    """Aligned columns, one per key of the rows."""
    if not rows:
        return ["(none)"]
    keys = list(rows[0])
    cells = [[k.upper() for k in keys]] + [[_cell(r.get(k)) for k in keys] for r in rows]
    widths = [max(len(c[i]) for c in cells) for i in range(len(keys))]
    return ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in cells]


def _rounded(v):
    """Floats to two decimals, inside lists too: 121.15414501221026 -> 121.15."""
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, list):
        return [_rounded(x) for x in v]
    return v


def _short(v) -> str:
    text = "unset" if v is None else json.dumps(_rounded(v), ensure_ascii=False)
    return text if len(text) <= 40 else text[:37] + "..."


# What each action looks like: a coloured mark and the verb's colour. click.echo
# drops the colour when stdout is not a terminal.
_STYLE = {"create": ("+", "green"), "update": ("~", "yellow"),
          "delete": ("-", "red"), "unchanged": ("=", None)}


def _field_name(field: str) -> str:
    """flags.world.hexmap.label_pos -> hexmap.label_pos: the world scope is noise."""
    return field.removeprefix("flags.world.")


def _change_lines(result: dict) -> list[str]:
    """A write's result as sentences, one changed field per indented line:

        ~ updated page "X" (id)
            players  inherit -> observer
    """
    dry = result["dry_run"]
    past = {"create": "created", "update": "updated", "delete": "deleted"}
    lines = []
    for c in result["changes"]:
        a = c["action"]
        verb = a if a == "unchanged" else f"would {a}" if dry else past[a]
        mark, colour = _STYLE[a]
        head = click.style(f"{mark} {verb}", fg=colour, bold=True, dim=colour is None)
        if "count" in c:
            what = ", ".join(c["fields"]) if "fields" in c else f"{c['first']} ... {c['last']}"
            lines.append(f"{head} {c['count']} {c['kind']}s: {what}")
            continue
        line = f"{head} {c['kind']}"
        if "name" in c:
            line += " " + click.style(f'"{c["name"]}"', bold=True)
        if "id" in c:
            line += " " + click.style(f"({c['id']})", dim=True)
        lines.append(line)
        fields = c.get("fields", {})
        width = max((len(_field_name(f)) for f in fields), default=0)
        for field, (old, new) in fields.items():
            name = click.style(_field_name(field).ljust(width), fg="cyan")
            if isinstance(old, dict) or isinstance(new, dict):     # long text: {"chars": n}
                old, new = (f"{(v or {}).get('chars', 0)} chars" for v in (old, new))
            else:
                old, new = _short(old), _short(new)
            arrow = click.style("->", dim=True)
            lines.append(f"    {name}  {click.style(old, dim=True)} {arrow} {click.style(new, bold=True)}")
    lines = lines or [click.style("would change nothing" if dry else "no changes", dim=True)]
    if "state" in result:
        lines += [""] + _columns([result["state"]])
    if "note" in result:
        lines += [""] + result["note"].splitlines()
    return lines


def _render_json(data, layout=None) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def _render_table(data, layout=None) -> str:
    if layout:
        lines = layout(data)
    elif isinstance(data, dict) and "changes" in data:
        lines = _change_lines(data)
    elif isinstance(data, list):
        lines = _columns(data)
    else:                                   # one document: field per line
        lines = [f"{k}: {_cell(v)}" for k, v in data.items()]
    return "\n".join(lines)


RENDERERS = {"json": _render_json, "table": _render_table}
