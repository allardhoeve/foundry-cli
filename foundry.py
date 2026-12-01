#!/usr/bin/env python3
"""foundry -- CLI for Foundry VTT

Manages journal entries in a running Foundry world via Socket.io.
Credentials are loaded from .env (or env vars):
  FOUNDRY_URL, FOUNDRY_BASIC_USER, FOUNDRY_BASIC_PASS,
  FOUNDRY_WORLD, FOUNDRY_GM_USER, FOUNDRY_GM_PASSWORD
"""

import base64
import functools
import json
import os
import random
import re
import threading
import time
from pathlib import Path

import click
import requests
import socketio
from dotenv import load_dotenv

import hexgrid
import hexstyle

load_dotenv(Path(__file__).parent / ".env")


# ── Config ─────────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    cfg = {
        "url":         os.getenv("FOUNDRY_URL", ""),
        "basic_user":  os.getenv("FOUNDRY_BASIC_USER", ""),
        "basic_pass":  os.getenv("FOUNDRY_BASIC_PASS", ""),
        "world":       os.getenv("FOUNDRY_WORLD", ""),
        "gm_user":     os.getenv("FOUNDRY_GM_USER", ""),
        "gm_password": os.getenv("FOUNDRY_GM_PASSWORD", ""),
    }
    missing = [k for k in ("url", "world", "gm_user") if not cfg[k]]
    if missing:
        raise click.ClickException(f"Missing config: {', '.join(missing)}. Check .env")
    return cfg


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


# ── Change descriptions ────────────────────────────────────────────────────────
# Every write goes through FoundryClient._emit, which describes it against the
# documents read so far: what --dry-run prints, and what writes report.

_MISSING = object()
_ACCESS = {-1: "inherit", 0: "none", 1: "limited", 2: "observer", 3: "owner"}
_KIND = {"JournalEntry": "journal", "JournalEntryPage": "page",
         "JournalEntryCategory": "category", "Drawing": "drawing",
         "Scene": "scene", "Folder": "folder"}
_EMBEDDED = ("pages", "categories", "drawings")
_COLLAPSE = 5   # more documents than this in one write: one summary line


def _flatten(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and v:
            out |= _flatten(v, f"{prefix}{k}.")
        else:
            out[f"{prefix}{k}"] = v
    return out


def _lookup(doc: dict, path: str):
    for part in path.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return _MISSING
        doc = doc[part]
    return doc


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# ── Foundry client ─────────────────────────────────────────────────────────────

class FoundryClient:
    def __init__(self, cfg: dict):
        self._url = cfg["url"].rstrip("/")
        self._basic = (cfg["basic_user"], cfg["basic_pass"])
        self._world = cfg["world"]
        self._gm_user = cfg["gm_user"]
        self._gm_password = cfg["gm_password"]

        # dry_run: describe writes in self.changes but do not send them.
        self.dry_run = False
        self.changes: list[str] = []
        self._known: dict[str, dict] = {}   # documents read so far, by id
        self._connected = False

        self._http = requests.Session()
        if self._basic[0]:
            self._http.auth = self._basic

        self._sio = socketio.Client(logger=False, engineio_logger=False)
        self._ready = threading.Event()

        @self._sio.event
        def connect():
            self._ready.set()

    def _socket_headers(self) -> dict:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self._http.cookies.items())}
        if self._basic[0]:
            token = base64.b64encode(f"{self._basic[0]}:{self._basic[1]}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _check_world(self):
        r = self._http.get(f"{self._url}/api/status")
        r.raise_for_status()
        status = r.json()
        if not status.get("active"):
            raise click.ClickException("No world is active on this Foundry instance")
        active = status.get("world", "")
        if active != self._world:
            raise click.ClickException(
                f"Expected world '{self._world}' but '{active}' is active")

    # Each CLI process opens its own Socket.io connections, so many parallel
    # calls (e.g. MCP tools fired at once) can make Foundry miss a handshake.
    # Retry with exponential backoff plus jitter, so the retries spread out.
    _CONNECT_ATTEMPTS = 5
    _BACKOFF_BASE = 0.25   # seconds: ~0.25, 0.5, 1, 2 before attempts 2-5

    def _socket_connect(self, sio: socketio.Client) -> None:
        for attempt in range(self._CONNECT_ATTEMPTS):
            try:
                sio.connect(self._url, headers=self._socket_headers(), transports=["websocket"])
                return
            except socketio.exceptions.ConnectionError as e:
                if attempt == self._CONNECT_ATTEMPTS - 1:
                    raise click.ClickException(
                        f"Could not open a Socket.io connection to {self._url} after "
                        f"{self._CONNECT_ATTEMPTS} attempts ({e}). Foundry may be busy; "
                        "it is safe to retry.") from None
                delay = self._BACKOFF_BASE * 2 ** attempt
                time.sleep(delay + random.uniform(0, delay / 2))

    def _discover_user_id(self) -> str:
        result: list = [None]
        done = threading.Event()
        sio = socketio.Client(logger=False, engineio_logger=False)

        @sio.event
        def connect():
            def on_data(data):
                result[0] = data
                done.set()
            sio.emit("getJoinData", callback=on_data)

        self._socket_connect(sio)
        done.wait(timeout=10)
        sio.disconnect()

        data = result[0]
        if not data:
            raise click.ClickException("getJoinData returned no data")

        users = data.get("users", [])
        for u in users:
            if u.get("name", "").lower() == self._gm_user.lower():
                return u["_id"]

        names = [u.get("name") for u in users]
        raise click.ClickException(f"User '{self._gm_user}' not found. Available: {names}")

    def connect(self):
        self._check_world()
        self._http.get(f"{self._url}/join")
        user_id = self._user_id = self._discover_user_id()
        # v14 rejects the join POST without a same-origin fetch header, and
        # expects username + userId in place of the old lowercase userid.
        r = self._http.post(f"{self._url}/join",
                            headers={"Sec-Fetch-Site": "same-origin"},
                            json={"action": "join", "username": self._gm_user,
                                  "userId": user_id,
                                  "password": self._gm_password})
        r.raise_for_status()
        self._socket_connect(self._sio)
        if not self._ready.wait(timeout=10):
            raise click.ClickException("Socket.io connection timed out")
        self._connected = True

    def disconnect(self):
        if self._connected:
            self._sio.disconnect()
            self._connected = False

    def _emit(self, payload: dict) -> dict:
        """Send one modifyDocument request. Writes are recorded in
        self.changes first (see _record); updates that change nothing are not
        sent, and with dry_run no write is sent."""
        action = payload.get("action")
        if action not in ("create", "update", "delete"):
            return self._send(payload)
        op = payload["operation"]
        kind = _KIND.get(payload["type"], payload["type"])
        if action == "update":
            given = op["updates"]
            op["updates"] = [u for u in given if self._changed_paths(u) != []]
            if not op["updates"]:
                if len(given) == 1:
                    self.changes.append(self._record("unchanged", kind, self._known[given[0]["_id"]]))
                return {"result": [self._known[u["_id"]] for u in given]}
        self.changes += self._records(kind, action, op)
        if self.dry_run:
            if action == "create":
                return {"result": [d | {"_id": "(new)"} for d in op["data"]]}
            if action == "delete":
                return {"result": op["ids"]}
            return {"result": [_merge(self._known.get(u["_id"], {}), u) for u in op["updates"]]}
        r = self._send(payload)
        if action == "update":
            # Foundry returns only the diff; report the whole resulting document.
            r["result"] = [_merge(self._known.get(u["_id"], {}), u) for u in op["updates"]]
            for doc in r["result"]:
                if doc["_id"] in self._known:
                    self._known[doc["_id"]] = doc
        return r

    def _remember(self, docs: list) -> None:
        for d in docs:
            if isinstance(d, dict) and "_id" in d:
                self._known[d["_id"]] = d
                for key in _EMBEDDED:
                    self._remember(d.get(key) or [])

    def _changed_paths(self, update: dict) -> list[str] | None:
        """Paths an update would change; None if the document was never read."""
        before = self._known.get(update["_id"])
        if before is None:
            return None
        return [k for k, v in _flatten({k: v for k, v in update.items() if k != "_id"}).items()
                if _lookup(before, k) != v]

    # A change record is data, not a sentence; renderers word it:
    #   {"action": "update", "kind": "page", "id": "...", "name": "Grimlash",
    #    "fields": {"access": ["inherit", "observer"], "text.content": [{"chars": 14}, {"chars": 69}]}}
    # More than _COLLAPSE documents in one write become one record with
    # "count" plus "first"/"last" names, or for updates the changed "fields" paths.

    def _name(self, doc: dict) -> str | None:
        hm = doc.get("flags", {}).get("world", {}).get("hexmap", {})
        if "name" in doc:
            return doc["name"]
        if hm:
            return f"{hm.get('kind')} {hm.get('hex')}"
        return None

    def _field_value(self, path: str, v):
        """A value as an agent wants to read it: access words, names for ids
        of documents read before, and a length instead of long text."""
        if v is _MISSING:
            return None
        if path == "ownership.default":
            return _ACCESS.get(v, v)
        if isinstance(v, str) and v in self._known and "name" in self._known[v]:
            return self._known[v]["name"]
        if isinstance(v, str) and len(v) > 40:
            return {"chars": len(v)}
        return v

    def _record(self, action: str, kind: str, doc: dict, update: dict | None = None) -> dict:
        rec = {"action": action, "kind": kind, "id": doc.get("_id"), "name": self._name(doc)}
        if update is not None:
            paths = self._changed_paths(update)
            if paths is None:   # never read: list what is sent, without old values
                paths = [k for k in _flatten(update) if k != "_id"]
            rec["fields"] = {
                ("access" if path == "ownership.default" else path):
                    [self._field_value(path, _lookup(doc, path)),
                     self._field_value(path, _lookup(update, path))]
                for path in paths}
        return {k: v for k, v in rec.items() if v is not None}

    def _records(self, kind: str, action: str, op: dict) -> list[dict]:
        if action == "create":
            docs = op["data"]
        elif action == "delete":
            docs = [self._known.get(i, {"_id": i}) for i in op["ids"]]
        else:
            docs = op["updates"]
        if len(docs) > _COLLAPSE:
            rec = {"action": action, "kind": kind, "count": len(docs)}
            if action == "update":
                rec["fields"] = sorted({p for u in docs for p in (self._changed_paths(u) or [])})
            else:
                rec |= {"first": self._name(docs[0]), "last": self._name(docs[-1])}
            return [rec]
        if action == "update":
            return [self._record(action, kind, self._known.get(u["_id"], {"_id": u["_id"]}), u)
                    for u in docs]
        return [self._record(action, kind, d) for d in docs]

    def _send(self, payload: dict) -> dict:
        if not self._connected:
            self.connect()
        result: list = [None]
        done = threading.Event()

        def ack(response):
            result[0] = response
            done.set()

        self._sio.emit("modifyDocument", payload, callback=ack)
        if not done.wait(timeout=15):
            raise click.ClickException("No response from Foundry (timeout)")
        r = result[0]
        if r.get("error"):
            raise click.ClickException(r["error"].get("message", str(r["error"])))
        return r

    def _get(self, doc_type: str, query: dict | None = None, pack: str | None = None) -> list:
        operation: dict = {"query": query or {}}
        if pack is not None:
            operation["pack"] = pack
        r = self._emit({
            "type": doc_type,
            "action": "get",
            "operation": operation,
        })
        docs = r.get("result", [])
        self._remember(docs)
        return docs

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


# ── CLI ─────────────────────────────────────────────────────────────────────────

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
    """A write's result as sentences: 'updated page "X" (id): access inherit -> observer'."""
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


_RENDERERS = {"json": _render_json, "table": _render_table}

_full_opt = click.option("--full", is_flag=True,
                         help="Print the raw Foundry documents instead of the summary (large).")


def _rendered(f, layout=None):
    """Add --format and render what f returns. layout(data) -> lines replaces
    the table renderer's default look for this command."""
    @functools.wraps(f)
    def wrapper(*args, fmt: str, **kwargs):
        click.echo(_RENDERERS[fmt](f(*args, **kwargs), layout))

    return click.option(
        "--format", "fmt", type=click.Choice(list(_RENDERERS)),
        default=lambda: os.getenv("FOUNDRY_FORMAT", "json"),
        show_default="json, or $FOUNDRY_FORMAT",
        help="json for agents, table for people.")(wrapper)


def _with_client(f, dry_run: bool, args, kwargs):
    client = FoundryClient(_load_config())   # connects on first use
    client.dry_run = dry_run
    try:
        return client, f(client, *args, **kwargs)
    finally:
        client.disconnect()


def _read_command(summary=None, layout=None):
    """Decorator for commands that read; put it right above the def.

    The command gets a client as its first argument and returns documents
    (a list, or one). The output is summary(doc) per document, or with
    --full (offered when there is a summary) the raw documents.
    """
    def deco(f):
        @functools.wraps(f)
        def wrapper(*args, full: bool = False, **kwargs):
            _, docs = _with_client(f, False, args, kwargs)
            if full or summary is None:
                return docs
            return [summary(d) for d in docs] if isinstance(docs, list) else summary(docs)

        command = _rendered(wrapper, layout)
        return _full_opt(command) if summary is not None else command
    return deco


def _write_command(f):
    """Decorator for commands that write; put it right above the def.

    Adds --dry-run and calls the command with a client as its first argument.
    The output is {"dry_run", "changes": [change records], "state": what the
    command returned if a dict, "note": if a str}; state and note only on a
    real run. Commands never look at --dry-run: the client sends no writes
    on a dry run.
    """
    @functools.wraps(f)
    def wrapper(*args, dry_run: bool, **kwargs):
        client, result = _with_client(f, dry_run, args, kwargs)
        out = {"dry_run": dry_run, "changes": client.changes}
        if not dry_run and result:
            out["state" if isinstance(result, dict) else "note"] = result
        return out

    return click.option("--dry-run", is_flag=True,
                        help="Show what would change and write nothing.")(_rendered(wrapper))


_COMMAND_TREE = """\
  actor list  [--full]
  actor show  [--name NAME]

  compendium get UUID

  journal list    [--full]
  journal upsert  --title NAME  [--folder FOLDER]  [--public]
  journal delete  --title NAME

  journal category list    --journal NAME  [--full]
  journal category upsert  --journal NAME  --name NAME
  journal category delete  --journal NAME  --name NAME

  journal page list    --journal NAME  [--full]
  journal page upsert  --journal NAME  --title NAME
                       [--category NAME]  [--level 1-6]  [--public]
                       [--before TITLE | --after TITLE]
                       (--content HTML | --content-file PATH)
  journal page show    --journal NAME  --title NAME  [--full]
  journal page reorder --journal NAME  --title NAME [--title NAME ...]
  journal page delete  --journal NAME  --title NAME

  hexmap init      --scene NAME  --size COLSxROWS  [--shifted even|odd]
  hexmap calibrate --scene NAME  [--label-pos top|center|bottom]
  hexmap numbers   --scene NAME  [--remove]
  hexmap label     HEX [TEXT]  --scene NAME  [--public | --hidden]  [--pos POS]
  hexmap unlabel   HEX  --scene NAME
  hexmap list      --scene NAME

  Output is JSON; --format table (or FOUNDRY_FORMAT=table) is for people.
  Every write command takes --dry-run: print what would change, write nothing.
"""


# ── Compact JSON ───────────────────────────────────────────────────────────────
# Reads print one summary per document; --full prints the raw Foundry
# documents (large: page HTML, actor items, _stats).

def _access(doc: dict) -> str | None:
    """Default (all players) ownership as a word; per-user grants are ignored."""
    level = doc.get("ownership", {}).get("default")
    return _ACCESS.get(level, level)


def _actor_summary(a: dict) -> dict:
    return {"id": a["_id"], "name": a["name"], "type": a.get("type"),
            "folder": a.get("folder")}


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


class _VerbatimEpilog(click.Group):
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Commands:\n")
            formatter.write(self.epilog)


class _Arg(click.Argument):
    """A click argument with help text; the MCP server uses it as the
    parameter description (plain click arguments have none)."""
    def __init__(self, *args, help: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.help = help


_journal_opt = click.option("--journal", "journal_name", required=True,
                            help="Journal name, exact (case-sensitive).")


@click.group(cls=_VerbatimEpilog, epilog=_COMMAND_TREE)
def cli():
    """Foundry VTT CLI — manage world content via Socket.io."""


@cli.group()
def actor():
    """Read actors."""


@actor.command("list")
@_read_command(_actor_summary)
def actor_list(client: FoundryClient):
    """List all actors.

    Fields: id, name, type (e.g. Player, NPC), folder (id or null).
    """
    return client.get_actors()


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


@actor.command("show")
@click.option("--name", default=None,
              help="Actor name, exact. Omit for every actor of type Player.")
@_read_command(layout=_attack_table)
def actor_show(client: FoundryClient, name: str | None):
    """Show what feeds a Shadowdark character's attack rolls.

    Per actor: name, type, level, abilities (base score and the modifier
    computed from it), weapons (type, range, equipped, attack bonuses) and
    every effect whose key touches roll.*, bonuses.*attack* or an ability
    score, with its source item and flags for disabled and not transferred.
    Values are as stored: ability scores are before effects, and effect
    formulas are not evaluated.
    """
    return client.actor_show(name)


@cli.group()
def compendium():
    """Read compendium documents."""


@compendium.command("get")
@click.argument("uuid", cls=_Arg,
                help="Compendium UUID, e.g. Compendium.shadowdark.properties.Item.jq0m0lGb7QOCSJXL")
@_read_command()
def compendium_get(client: FoundryClient, uuid: str):
    """Print one raw compendium document, embedded effects included.

    Compendium UUIDs appear in actor data where items link to their source.
    """
    return client.compendium_get(uuid)


@cli.group()
def journal():
    """Journal entries, their categories and their pages."""


# ── journal list / upsert / delete ────────────────────────────────────────────

@journal.command("list")
@_read_command(_journal_summary)
def journal_list(client: FoundryClient):
    """List all journal entries.

    Fields: id, name, folder (id or null), access (players' default:
    none, limited, observer, owner), pages and categories (counts).
    """
    return client.get_journals()


@journal.command("upsert")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@click.option("--folder", default=None,
              help="Journal folder name (case-insensitive); created if absent. "
                   "Omit to leave the folder as is.")
@click.option("--public", is_flag=True,
              help="Players can see the journal (observer). Without it the journal "
                   "is set to private (none), even if it was public.")
@_write_command
def journal_upsert_cmd(client: FoundryClient, title: str, folder: str | None, public: bool):
    """Create a journal entry, or update its access and folder.

    If several journals have this name, the first one is updated.
    Returns the changes and the resulting state (fields as in journal list).
    """
    return _journal_summary(client.journal_upsert(title, folder=folder, public=public))


@journal.command("delete")
@click.option("--title", required=True, help="Journal name, exact (case-sensitive).")
@_write_command
def journal_delete_cmd(client: FoundryClient, title: str):
    """Delete every journal with this name, with all their pages.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not client.journal_delete(title):
        raise click.ClickException(f"Not found: {title}")


# ── journal category ──────────────────────────────────────────────────────────

@journal.group()
def category():
    """Named groups of pages within a journal."""


@category.command("list")
@_journal_opt
@_read_command(_category_summary)
def category_list(client: FoundryClient, journal_name: str):
    """List categories in a journal.

    Fields: id, name, sort.
    """
    return client.category_list(journal_name)


@category.command("upsert")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
def category_upsert_cmd(client: FoundryClient, journal_name: str, name: str):
    """Create a category; does nothing if one with this name exists.

    Returns the changes and the resulting state (fields as in category list).
    """
    return _category_summary(client.category_upsert(journal_name, name))


@category.command("delete")
@_journal_opt
@click.option("--name", required=True, help="Category name, exact (case-sensitive).")
@_write_command
def category_delete_cmd(client: FoundryClient, journal_name: str, name: str):
    """Delete every category with this name in the journal.

    Its pages stay and list with no category. No confirmation: use
    --dry-run to see what would go. Fails if none matches.
    """
    if not client.category_delete(journal_name, name):
        raise click.ClickException(f"Not found: {name}")


# ── journal page ──────────────────────────────────────────────────────────────

@journal.group()
def page():
    """Content pages within a journal."""


@page.command("list")
@_journal_opt
@_read_command(_page_summary)
def page_list(client: FoundryClient, journal_name: str):
    """List pages in a journal.

    Fields: id, name, type, category (name or null), level (1-6), access
    (players' default: inherit = follows the journal, none, limited,
    observer, owner), sort. Read one page's content with page show.
    """
    return client.page_list(journal_name)


@page.command("show")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_read_command(lambda p: _page_summary(p) | {"content": p.get("text", {}).get("content")})
def page_show_cmd(client: FoundryClient, journal_name: str, title: str):
    """Print one page: the page list fields plus its HTML content.

    Fails if no page or several pages have this title.
    """
    return client.page_show(journal_name, title)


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
def page_upsert_cmd(client: FoundryClient, journal_name: str, title: str,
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

    return _page_summary(client.page_upsert(journal_name, title, category_name, level,
                                            public, content, before=before, after=after))


@page.command("delete")
@_journal_opt
@click.option("--title", required=True, help="Page title, exact (case-sensitive).")
@_write_command
def page_delete_cmd(client: FoundryClient, journal_name: str, title: str):
    """Delete every page with this title in the journal.

    No confirmation: use --dry-run to see what would go. Fails if none matches.
    """
    if not client.page_delete(journal_name, title):
        raise click.ClickException(f"Not found: {title}")


@page.command("reorder")
@_journal_opt
@click.option("--title", "titles", required=True, multiple=True,
              help="Page title; repeat in the new order.")
@_write_command
def page_reorder_cmd(client: FoundryClient, journal_name: str, titles: tuple[str, ...]):
    """Set the page sort order.

    \b
    Example:
      foundry journal page reorder --journal Lore --title Intro --title Towns
    Gives the listed pages sort values 100000, 200000, ... in that order.
    Pages not listed keep their sort value. Fails if a title is not found.
    """
    client.page_reorder(journal_name, list(titles))


# ── hexmap ────────────────────────────────────────────────────────────────────

_HEXMAP_HELP = """\
  Hex numbers are CCRR: column then row, both from 01, as printed on the
  map. 0816 = column 08, row 16; "816" means the same.

  One-time setup per scene:

  1. foundry hexmap init --scene Landel --size 10x17
       Places two magenta anchor hexagons (GM-only) for the corner
       hexes 0101 and 1017. --size is the map's columns x rows.
  2. In Foundry, drag each anchor until its outline sits exactly on
       the printed hex with that number. Move only; don't resize.
       If the scene's grid is aligned to the map, the anchor snaps
       onto the hex for you.
  3. foundry hexmap calibrate --scene Landel
       Reads the anchors and stores the grid on the scene.
  4. foundry hexmap numbers --scene Landel
       Puts a number tag in the top of every hex. Check they all sit
       in their hexes; if not, drag the anchors, calibrate, and run
       numbers again (it replaces the old ones).
       Numbers are visible to players too. Remove them with --remove.

  Labels (one per hex; new labels start hidden from players):

    foundry hexmap label 0816 "Wormden Keep" --scene Landel
    foundry hexmap label 0816 --public --scene Landel     (reveal)
    foundry hexmap label 0816 --hidden --scene Landel     (hide again)
    foundry hexmap unlabel 0816 --scene Landel
    foundry hexmap list --scene Landel

  Labels are ordinary Foundry Drawings: you can also drag them and
  hide/reveal them by hand (right-click > eye). The CLI never moves a
  label or changes its visibility unless you ask it to. Changing a
  label's text resizes its box around where the label is now.

  Labels and numbers use Drawing Role "Information", so they show
  through fog of war. Labels made by older versions are switched over
  the next time hexmap label updates them; re-running it with the
  label's current text is enough. Re-run numbers to replace old tags.

  Optional companion module "Foundry CLI Companion", in module/ of
  this repository: adds "Name labels" and "Hex labels" (the numbers)
  toggles to the Tokens toolbar, so each user can show or hide them on
  their own screen. Keys: L for name labels, H for hex labels. Each
  user's choice is remembered in their browser; both start switched
  off. Without the module, labels always show.
"""


class _WorkflowGroup(click.Group):
    """A group whose epilog is a verbatim workflow description. The MCP server
    puts it in its instructions once and points each of the group's tools there."""
    def format_epilog(self, ctx, formatter):
        if self.epilog:
            formatter.write_paragraph()
            formatter.write("Workflow:\n\n")
            formatter.write(self.epilog)


_scene_opt = click.option("--scene", "scene_name", required=True,
                          help="Scene name, exactly as in Foundry's sidebar.")


@cli.group(cls=_WorkflowGroup, epilog=_HEXMAP_HELP)
def hexmap():
    """Put labels on a hex map scene (POI names, GM-only or public)."""


@hexmap.command("init")
@_scene_opt
@click.option("--size", required=True, metavar="COLSxROWS",
              help="Columns x rows of the printed map, e.g. 10x17.")
@click.option("--shifted", type=click.Choice(["even", "odd"]), default="even",
              show_default=True,
              help="Which rows (pointy-top hexes) or columns (flat-top) sit half a hex "
                   "over on the printed map: even = 02, 04, ...; odd = 01, 03, ....")
@_write_command
def hexmap_init_cmd(client: FoundryClient, scene_name: str, size: str, shifted: str):
    """Place the two anchor hexagons used for calibration.

    \b
    Example:
      foundry hexmap init --scene Landel --size 10x17
    Safe to re-run: anchors you already dragged stay where they are.
    Then drag the anchors onto their printed hexes and run calibrate.
    """
    try:
        cols_rows = hexgrid.parse_size(size)
    except ValueError as e:
        raise click.BadParameter(str(e), param_hint="--size") from None
    anchors = client.hexmap_init(scene_name, cols_rows, shifted)
    hexes = sorted(d["flags"]["world"]["hexmap"]["hex"] for d in anchors)
    return (f"Anchors on '{scene_name}': {', '.join(hexes)} (GM-only, magenta).\n"
            "Next: in Foundry, drag each anchor so its outline sits exactly on the\n"
            "printed hex with that number, then run:\n"
            f'  foundry hexmap calibrate --scene "{scene_name}"')


@hexmap.command("calibrate")
@_scene_opt
@click.option("--label-pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Where labels sit within a hex (default: bottom, or the previous choice).")
@_write_command
def hexmap_calibrate_cmd(client: FoundryClient, scene_name: str, label_pos: str | None):
    """Read the anchors and store the hex grid on the scene.

    \b
    Example:
      foundry hexmap calibrate --scene Landel
    Re-run any time after moving the anchors. Existing labels and
    numbers are not moved; re-run numbers, and re-place a label with:
    hexmap label HEX --pos bottom
    """
    r = client.hexmap_calibrate(scene_name, label_pos)
    for w in r["warnings"]:
        click.echo(f"WARNING: {w}", err=True)
    cal, exp = r["calibration"], r["expected"]
    return (f"Calibrated '{scene_name}': hex 0101 centre at "
            f"({cal['origin'][0]:.0f}, {cal['origin'][1]:.0f})\n"
            f"  column step {cal['col_step']:.1f}px (grid: {exp['col_step']:.1f})\n"
            f"  row step    {cal['row_step']:.1f}px (grid: {exp['row_step']:.1f})\n"
            f"  labels at   {r['label_pos']}\n"
            f'Check it: foundry hexmap numbers --scene "{scene_name}"')


@hexmap.command("numbers")
@_scene_opt
@click.option("--remove", is_flag=True, help="Remove the numbers instead of drawing them.")
@_write_command
def hexmap_numbers_cmd(client: FoundryClient, scene_name: str, remove: bool):
    """Put a number tag in the top of every hex (visible to everyone).

    \b
    Examples:
      foundry hexmap numbers --scene Landel           draw (replaces old ones)
      foundry hexmap numbers --scene Landel --remove  remove them
    Also the check after calibrating. Labels are never touched.
    """
    client.hexmap_numbers(scene_name, remove)
    if not remove:
        return ("Numbers are visible to players. Remove them with:\n"
                f'  foundry hexmap numbers --scene "{scene_name}" --remove')


@hexmap.command("label")
@click.argument("hex_id", metavar="HEX", cls=_Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@click.argument("text", required=False, cls=_Arg,
                help="Label text. Omit to change only visibility (--public/--hidden) or --pos.")
@_scene_opt
@click.option("--public/--hidden", "public", default=None,
              help="Show the label to players, or hide it (new labels start hidden).")
@click.option("--pos", type=click.Choice(list(hexgrid.LABEL_POSITIONS)),
              help="Re-place the label within its hex (default: the scene's label position).")
@_write_command
def hexmap_label_cmd(client: FoundryClient, hex_id: str, text: str | None, scene_name: str,
                     public: bool | None, pos: str | None):
    """Create or update the label on one hex (one label per hex).

    \b
    Examples:
      foundry hexmap label 0816 "Wormden Keep" --scene Landel   (new, GM-only)
      foundry hexmap label 0816 --public --scene Landel         (reveal)
      foundry hexmap label 1015 "Wormden" --scene Landel        (another hex)
    Changing the text keeps the label's position and visibility.
    Returns the changes and the label's state (fields as in hexmap list).
    """
    if text is None and public is None and pos is None:
        raise click.UsageError("Give TEXT, --public/--hidden, or --pos")
    d = client.hexmap_label(scene_name, hex_id, text, public, pos)
    return {"hex": d["_hex"], "text": d.get("text", ""), "hidden": d.get("hidden", False),
            "_id": d["_id"]}


@hexmap.command("unlabel")
@click.argument("hex_id", metavar="HEX", cls=_Arg,
                help="Hex number CCRR, e.g. 0816 (column 08, row 16).")
@_scene_opt
@_write_command
def hexmap_unlabel_cmd(client: FoundryClient, hex_id: str, scene_name: str):
    """Remove the label from one hex. Fails if the hex has no label.

    \b
    Example:
      foundry hexmap unlabel 0816 --scene Landel
    """
    if not client.hexmap_unlabel(scene_name, hex_id):
        raise click.ClickException(f"No label on hex {hex_id} in '{scene_name}'")


@hexmap.command("list")
@_scene_opt
@_read_command()
def hexmap_list_cmd(client: FoundryClient, scene_name: str):
    """List the labels on a scene, with who can see them.

    Fields: hex, text, hidden (true = GM only), _id (the Drawing's id).
    """
    return client.hexmap_list(scene_name)


if __name__ == "__main__":
    cli()
