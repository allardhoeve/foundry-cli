"""FoundryClient: every feature's operations on Foundry documents."""

import re

import click

import hexgrid
import hexstyle
from foundry_cli.documents import Documents


# ── Foundry ownership constants ────────────────────────────────────────────────

_INHERIT  = -1
_NONE     = 0
_OBSERVER = 2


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



class FoundryClient(Documents):
    def _find_journal(self, name: str) -> dict:
        for j in self._get("JournalEntry"):
            if j["name"] == name:
                return j
        raise click.ClickException(f"Journal '{name}' not found")

    def _find_or_create_folder(self, name: str) -> str:
        for f in self._get("Folder", {"type": "JournalEntry"}):
            if f["name"].lower() == name.lower():
                return f["_id"]
        r = self._emit({
            "type": "Folder",
            "action": "create",
            "operation": {"data": [{"name": name, "type": "JournalEntry"}]},
        })
        return r["result"][0]["_id"]

    # ── Actor ─────────────────────────────────────────────────────────────────

    def get_actors(self) -> list:
        return self._get("Actor")

    def actor_show(self, name: str | None = None) -> list[dict]:
        """Attack-relevant inputs per Player actor (Shadowdark). Raw values, no math."""
        actors = self.get_actors()
        if name is not None:
            actors = [a for a in actors if a["name"] == name]
            if not actors:
                raise click.ClickException(f"Actor '{name}' not found")
        else:
            actors = [a for a in actors if a.get("type") == "Player"]
        return [_attack_inputs(a) for a in sorted(actors, key=lambda a: a["name"])]

    # ── Compendium ────────────────────────────────────────────────────────────

    def compendium_get(self, uuid: str) -> dict:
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
            docs = self._get(doc_type, {"_id": doc_id}, pack=pack)
        except click.ClickException as e:
            # Foundry reports an unknown pack as a JS TypeError on packData.
            if "packData" in e.message:
                raise click.ClickException(f"Compendium pack '{pack}' not found") from None
            raise
        if not docs:
            raise click.ClickException(f"Document '{doc_id}' not found in compendium '{pack}'")
        return docs[0]

    # ── Journal ───────────────────────────────────────────────────────────────

    def get_journals(self) -> list:
        return self._get("JournalEntry")

    def journal_upsert(self, title: str, folder: str | None, public: bool) -> dict:
        folder_id = self._find_or_create_folder(folder) if folder else None
        ownership = {"default": _OBSERVER if public else _NONE}
        existing = [j for j in self.get_journals() if j["name"] == title]

        if existing:
            update: dict = {"_id": existing[0]["_id"], "ownership": ownership}
            if folder_id is not None:
                update["folder"] = folder_id
            r = self._emit({
                "type": "JournalEntry",
                "action": "update",
                "operation": {"updates": [update]},
            })
            return r["result"][0]

        data: dict = {"name": title, "ownership": ownership}
        if folder_id is not None:
            data["folder"] = folder_id
        r = self._emit({
            "type": "JournalEntry",
            "action": "create",
            "operation": {"data": [data]},
        })
        return r["result"][0]

    def journal_delete(self, title: str) -> bool:
        matches = [j for j in self.get_journals() if j["name"] == title]
        if not matches:
            return False
        self._emit({
            "type": "JournalEntry",
            "action": "delete",
            "operation": {"ids": [j["_id"] for j in matches]},
        })
        return True

    # ── Category ──────────────────────────────────────────────────────────────

    def category_list(self, journal_name: str) -> list:
        return self._find_journal(journal_name).get("categories", [])

    def category_upsert(self, journal_name: str, name: str) -> dict:
        j = self._find_journal(journal_name)
        for cat in j.get("categories", []):
            if cat["name"] == name:
                return cat
        r = self._emit({
            "type": "JournalEntryCategory",
            "action": "create",
            "operation": {
                "data": [{"name": name}],
                "parentUuid": f"JournalEntry.{j['_id']}",
            },
        })
        return r["result"][0]

    def category_delete(self, journal_name: str, name: str) -> bool:
        j = self._find_journal(journal_name)
        matches = [c for c in j.get("categories", []) if c["name"] == name]
        if not matches:
            return False
        self._emit({
            "type": "JournalEntryCategory",
            "action": "delete",
            "operation": {
                "ids": [c["_id"] for c in matches],
                "parentUuid": f"JournalEntry.{j['_id']}",
            },
        })
        return True

    # ── Page ──────────────────────────────────────────────────────────────────

    def page_list(self, journal_name: str) -> list:
        j = self._find_journal(journal_name)
        cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
        pages = j.get("pages", [])
        for p in pages:
            p["_category_name"] = cat_map.get(p.get("category"), "")
        return pages

    def page_show(self, journal_name: str, title: str) -> dict:
        pages = self.page_list(journal_name)
        matches = [p for p in pages if p["name"] == title]
        if not matches:
            raise click.ClickException(f"Page '{title}' not found in journal '{journal_name}'")
        if len(matches) > 1:
            ids = ", ".join(p["_id"] for p in matches)
            raise click.ClickException(
                f"{len(matches)} pages are named '{title}' in '{journal_name}' ({ids}); "
                "rename one so the name is unique")
        return matches[0]

    def page_upsert(self, journal_name: str, title: str, category_name: str | None,
                    level: int, public: bool, content: str,
                    index: int | None = None,
                    before: str | None = None,
                    after: str | None = None) -> dict:
        j = self._find_journal(journal_name)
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
            r = self._emit({
                "type": "JournalEntryPage",
                "action": "update",
                "operation": {
                    "updates": [{"_id": existing[0]["_id"], **page_data}],
                    "parentUuid": parent_uuid,
                },
            })
        else:
            r = self._emit({
                "type": "JournalEntryPage",
                "action": "create",
                "operation": {
                    "data": [page_data],
                    "parentUuid": parent_uuid,
                },
            })

        if sort_updates:
            self._emit({
                "type": "JournalEntryPage",
                "action": "update",
                "operation": {"updates": sort_updates, "parentUuid": parent_uuid},
            })

        page = dict(r["result"][0])
        cat_map = {c["_id"]: c["name"] for c in j.get("categories", [])}
        page["_category_name"] = cat_map.get(page.get("category"), "")
        return page

    def page_reorder(self, journal_name: str, titles: list[str]) -> int:
        j = self._find_journal(journal_name)
        parent_uuid = f"JournalEntry.{j['_id']}"
        by_name = {p["name"]: p for p in j.get("pages", [])}
        missing = [t for t in titles if t not in by_name]
        if missing:
            raise click.ClickException(f"Pages not found: {', '.join(missing)}")
        updates = [
            {"_id": by_name[t]["_id"], "sort": (i + 1) * 100000}
            for i, t in enumerate(titles)
        ]
        self._emit({
            "type": "JournalEntryPage",
            "action": "update",
            "operation": {"updates": updates, "parentUuid": parent_uuid},
        })
        return len(updates)

    def page_delete(self, journal_name: str, title: str) -> bool:
        j = self._find_journal(journal_name)
        matches = [p for p in j.get("pages", []) if p["name"] == title]
        if not matches:
            return False
        self._emit({
            "type": "JournalEntryPage",
            "action": "delete",
            "operation": {
                "ids": [p["_id"] for p in matches],
                "parentUuid": f"JournalEntry.{j['_id']}",
            },
        })
        return True

    # ── Hex map ───────────────────────────────────────────────────────────────
    # Everything the tool draws on a scene is a Drawing tagged with
    # flags.world.hexmap = {"kind": "anchor" | "number" | "label", "hex": "CCRR"}.
    # The scene keeps its setup and calibration in flags.world.hexmap.

    def _find_scene(self, name: str) -> dict:
        scenes = self._get("Scene")
        matches = [s for s in scenes if s["name"] == name]
        if not matches:
            names = ", ".join(sorted(s["name"] for s in scenes)) or "(none)"
            raise click.ClickException(f"Scene '{name}' not found. Scenes: {names}")
        if len(matches) > 1:
            raise click.ClickException(
                f"{len(matches)} scenes are named '{name}'; rename one so the name is unique")
        scene = matches[0]
        grid_type = scene.get("grid", {}).get("type")
        try:
            hexgrid.orientation_for(grid_type)
        except ValueError:
            raise click.ClickException(
                f"Scene '{name}' does not use a hex grid (grid type {grid_type}). "
                "Set a hexagonal grid in the scene's Grid settings first.") from None
        return scene

    @staticmethod
    def _hexmap_cfg(scene: dict) -> dict:
        return scene.get("flags", {}).get("world", {}).get("hexmap", {})

    @staticmethod
    def _hexmap_drawings(scene: dict, kind: str) -> list[dict]:
        return [d for d in scene.get("drawings", [])
                if d.get("flags", {}).get("world", {}).get("hexmap", {}).get("kind") == kind]

    def _require_calibration(self, scene: dict) -> dict:
        cfg = self._hexmap_cfg(scene)
        if "calibration" not in cfg:
            n = scene["name"]
            if "size" not in cfg:
                raise click.ClickException(
                    f"Scene '{n}' has no hex map setup yet. Start with:\n"
                    f'  foundry hexmap init --scene "{n}" --size COLSxROWS')
            raise click.ClickException(
                f"Scene '{n}' is not calibrated yet. Drag the two anchor hexagons onto "
                f"their printed hexes, then run:\n  foundry hexmap calibrate --scene \"{n}\"")
        return cfg

    def _scene_emit(self, scene: dict, action: str, operation: dict) -> dict:
        operation["parentUuid"] = f"Scene.{scene['_id']}"
        return self._emit({"type": "Drawing", "action": action, "operation": operation})

    def _drawing_base(self, scene: dict, kind: str, hex_id: str) -> dict:
        data = {"author": self._user_id,
                "flags": {"world": {"hexmap": {"kind": kind, "hex": hex_id}}}}
        level = scene.get("initialLevel")
        if level:
            data["levels"] = [level]
        return data

    def _boxed_drawing(self, scene: dict, kind: str, hex_id: str, text: str,
                       x: float, y: float, style: dict, hidden: bool) -> dict:
        """Text in a filled box, visibly centred on (x, y).

        interface=True is Foundry's Drawing Role "Information": drawn in the
        interface group, above the fog of war, so labels and numbers stay
        readable in unexplored areas. `hidden` still keeps GM-only labels
        from players."""
        return (self._drawing_base(scene, kind, hex_id)
                | hexstyle.boxed_text(text, x, y, style)
                | {"hidden": hidden, "interface": True})

    def _scene_update_cfg(self, scene: dict, cfg: dict) -> None:
        self._emit({
            "type": "Scene", "action": "update",
            "operation": {"updates": [{"_id": scene["_id"],
                                       "flags": {"world": {"hexmap": cfg}}}]},
        })

    def hexmap_init(self, scene_name: str, size: tuple[int, int], shifted: str) -> list[dict]:
        """Place (or keep) the two anchor hexagons. Returns the anchors."""
        scene = self._find_scene(scene_name)
        grid = scene["grid"]
        orientation = hexgrid.orientation_for(grid["type"])
        cols, rows = size
        wanted = [(1, 1), (cols, rows)]
        wanted_ids = [hexgrid.fmt_hex(c, r) for c, r in wanted]

        existing = {d["flags"]["world"]["hexmap"]["hex"]: d
                    for d in self._hexmap_drawings(scene, "anchor")}
        stale = [d["_id"] for h, d in existing.items() if h not in wanted_ids]
        if stale:
            self._scene_emit(scene, "delete", {"ids": stale})

        w, h = hexgrid.hex_dims(grid["size"], orientation)
        rx, ry, rw, rh = hexgrid.scene_rect(scene["width"], scene["height"],
                                            scene.get("padding", 0), grid["size"], orientation)
        # Rough first guess: one hex in from the scene's top-left and bottom-right.
        guesses = {wanted_ids[0]: (rx + w, ry + h), wanted_ids[1]: (rx + rw - w, ry + rh - h)}
        new = []
        for hex_id in wanted_ids:
            if hex_id in existing:
                continue
            cx, cy = guesses[hex_id]
            new.append(self._drawing_base(scene, "anchor", hex_id) | {
                "x": round(cx - w / 2), "y": round(cy - h / 2),
                "shape": {"type": "p", "width": round(w), "height": round(h),
                          "points": hexgrid.hexagon_points(round(w), round(h), orientation)},
                "strokeWidth": 6, "strokeColor": "#ff00ff", "strokeAlpha": 1,
                "fillType": 0, "fillAlpha": 0,
                "text": f"ANCHOR\n{hex_id}", "fontSize": 36, "textColor": "#ff00ff",
                "textAlpha": 1, "hidden": True,
            })
        if new:
            self._scene_emit(scene, "create", {"data": new})

        cfg = dict(self._hexmap_cfg(scene))
        cfg.update({"size": [cols, rows], "shifted": shifted})
        self._scene_update_cfg(scene, cfg)
        scene = self._find_scene(scene_name)
        return self._hexmap_drawings(scene, "anchor")

    def hexmap_calibrate(self, scene_name: str, label_pos: str | None = None) -> dict:
        scene = self._find_scene(scene_name)
        cfg = dict(self._hexmap_cfg(scene))
        if "size" not in cfg:
            raise click.ClickException(
                f"Scene '{scene_name}' has no anchors yet. Start with:\n"
                f'  foundry hexmap init --scene "{scene_name}" --size COLSxROWS')
        cols, rows = cfg["size"]
        anchor_ids = [hexgrid.fmt_hex(1, 1), hexgrid.fmt_hex(cols, rows)]
        anchors = {d["flags"]["world"]["hexmap"]["hex"]: d
                   for d in self._hexmap_drawings(scene, "anchor")}
        missing = [h for h in anchor_ids if h not in anchors]
        if missing:
            raise click.ClickException(
                f"Anchor(s) {', '.join(missing)} not found on '{scene_name}' (deleted?). "
                f"Recreate them with:\n  foundry hexmap init --scene \"{scene_name}\" "
                f"--size {cols}x{rows}")

        def centre(d):
            return d["x"] + d["shape"]["width"] / 2, d["y"] + d["shape"]["height"] / 2

        grid = scene["grid"]
        orientation = hexgrid.orientation_for(grid["type"])
        a, b = (anchors[h] for h in anchor_ids)
        cal = hexgrid.calibrate((1, 1), centre(a), (cols, rows), centre(b),
                                orientation, cfg["shifted"])
        exp_col, exp_row = hexgrid.expected_steps(grid["size"], orientation)
        warnings = []
        for what, got, exp in (("column", cal["col_step"], exp_col),
                               ("row", cal["row_step"], exp_row)):
            if abs(got - exp) / exp > 0.03:
                warnings.append(
                    f"{what} step is {got:.1f}px but the scene grid implies {exp:.1f}px. "
                    "An anchor may be on the wrong hex, or the grid size doesn't match the map.")
        cfg["calibration"] = cal
        cfg["label_pos"] = label_pos or cfg.get("label_pos", "bottom")
        self._scene_update_cfg(scene, cfg)
        return {"calibration": cal, "expected": {"col_step": exp_col, "row_step": exp_row},
                "label_pos": cfg["label_pos"], "warnings": warnings}

    def hexmap_numbers(self, scene_name: str, remove: bool = False) -> int:
        """Replace the hex-number layer (or just remove it). Returns hexes drawn.

        Numbers aren't secret: they're visible to players too, and each user
        switches them on or off with the homebrew module's toolbar toggle."""
        scene = self._find_scene(scene_name)
        old = [d["_id"] for d in self._hexmap_drawings(scene, "number")]
        if old:
            self._scene_emit(scene, "delete", {"ids": old})
        if remove:
            return 0
        cfg = self._require_calibration(scene)
        cal, (cols, rows) = cfg["calibration"], cfg["size"]
        data = []
        for c in range(1, cols + 1):
            for r in range(1, rows + 1):
                x, y = hexgrid.number_point(cal, c, r)
                hex_id = hexgrid.fmt_hex(c, r)
                data.append(self._boxed_drawing(scene, "number", hex_id, hex_id, x, y,
                                                hexstyle.NUMBER_STYLE, hidden=False))
        self._scene_emit(scene, "create", {"data": data})
        return len(data)

    def hexmap_label(self, scene_name: str, hex_str: str, text: str | None,
                     public: bool | None, pos: str | None) -> dict:
        scene = self._find_scene(scene_name)
        cfg = self._require_calibration(scene)
        try:
            col, row = hexgrid.parse_hex(hex_str, tuple(cfg["size"]))
        except ValueError as e:
            raise click.ClickException(str(e)) from None
        hex_id = hexgrid.fmt_hex(col, row)
        existing = [d for d in self._hexmap_drawings(scene, "label")
                    if d["flags"]["world"]["hexmap"]["hex"] == hex_id]
        cal = cfg["calibration"]

        if existing:
            d = existing[0]
            # interface: labels made before it was the default get moved above the fog.
            update: dict = {"_id": d["_id"], "interface": True}
            if public is not None:
                update["hidden"] = not public
            if text is not None or pos is not None:
                # Re-box around the label's current centre (which may have been
                # dragged by hand), or around the requested position.
                x, y = (hexgrid.label_point(cal, col, row, pos) if pos is not None
                        else hexstyle.box_centre(d))
                box = hexstyle.boxed_text(text if text is not None else d.get("text", ""),
                                          x, y, hexstyle.LABEL_STYLE)
                update |= {k: box[k] for k in ("x", "y", "shape", "text")}
            self._scene_emit(scene, "update", {"updates": [update]})
            return d | update | {"_hex": hex_id, "_created": False}

        if text is None:
            raise click.ClickException(
                f"Hex {hex_id} has no label yet; give its text, e.g.\n"
                f'  foundry hexmap label {hex_id} "POI name" --scene "{scene_name}"')
        x, y = hexgrid.label_point(cal, col, row, pos or cfg["label_pos"])
        data = self._boxed_drawing(scene, "label", hex_id, text, x, y,
                                   hexstyle.LABEL_STYLE, hidden=not public)
        r = self._scene_emit(scene, "create", {"data": [data]})
        return r["result"][0] | {"_hex": hex_id, "_created": True}

    def hexmap_list(self, scene_name: str) -> list[dict]:
        scene = self._find_scene(scene_name)
        labels = self._hexmap_drawings(scene, "label")
        return sorted(({"hex": d["flags"]["world"]["hexmap"]["hex"], "text": d.get("text", ""),
                        "hidden": d.get("hidden", False), "_id": d["_id"]} for d in labels),
                      key=lambda l: l["hex"])

    def hexmap_unlabel(self, scene_name: str, hex_str: str) -> bool:
        scene = self._find_scene(scene_name)
        try:
            hex_id = hexgrid.fmt_hex(*hexgrid.parse_hex(hex_str))
        except ValueError as e:
            raise click.ClickException(str(e)) from None
        ids = [d["_id"] for d in self._hexmap_drawings(scene, "label")
               if d["flags"]["world"]["hexmap"]["hex"] == hex_id]
        if not ids:
            return False
        self._scene_emit(scene, "delete", {"ids": ids})
        return True
