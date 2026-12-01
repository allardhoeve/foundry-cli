"""Renderers: json for agents, table for people."""

import json


# ── Output ────────────────────────────────────────────────────────────────────
# Commands return data; a renderer decides how it looks (as in Django REST
# framework). json is for agents and the default; table is for people. Set
# FOUNDRY_FORMAT=table in your shell to make it your default.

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


def _short(v) -> str:
    text = "unset" if v is None else json.dumps(v, ensure_ascii=False)
    return text if len(text) <= 40 else text[:37] + "..."


def _change_lines(result: dict) -> list[str]:
    """A write's result as sentences: 'updated page "X" (id): players inherit -> observer'."""
    dry = result["dry_run"]
    past = {"create": "created", "update": "updated", "delete": "deleted"}
    lines = []
    for c in result["changes"]:
        a = c["action"]
        verb = a if a == "unchanged" else f"would {a}" if dry else past[a]
        if "count" in c:
            what = ", ".join(c["fields"]) if "fields" in c else f"{c['first']} ... {c['last']}"
            lines.append(f"{verb} {c['count']} {c['kind']}s: {what}")
            continue
        line = f"{verb} {c['kind']}"
        if "name" in c:
            line += f' "{c["name"]}"'
        if "id" in c:
            line += f" ({c['id']})"
        parts = []
        for field, (old, new) in c.get("fields", {}).items():
            if isinstance(old, dict) or isinstance(new, dict):     # long text: {"chars": n}
                parts.append(f"{field} changed ({(old or {}).get('chars', 0)} -> "
                             f"{(new or {}).get('chars', 0)} chars)")
            else:
                parts.append(f"{field} {_short(old)} -> {_short(new)}")
        lines.append(line + (": " + ", ".join(parts) if parts else ""))
    lines = lines or ["would change nothing" if dry else "no changes"]
    if "state" in result:
        lines += _columns([result["state"]])
    if "note" in result:
        lines.append(result["note"])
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
