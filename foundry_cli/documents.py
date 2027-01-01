"""Documents read and written in one run: get, create, update and delete,
named after Foundry's own document actions. Underneath they keep a cache
of what was read, record what every write changes, and implement --dry-run."""

from collections.abc import Callable

from foundry_cli.connection import Connection

# ── Change descriptions ────────────────────────────────────────────────────────
# Every write goes through Documents._write, which describes it against the
# documents read so far: what --dry-run prints, and what writes report.

_MISSING = object()
# What players may do: ownership levels as words.
LEVELS = {-1: "inherit", 0: "none", 1: "limited", 2: "observer", 3: "owner"}
_KIND = {"JournalEntry": "journal", "JournalEntryPage": "page",
         "JournalEntryCategory": "category", "Drawing": "drawing",
         "Scene": "scene", "Folder": "folder", "Token": "token"}
_EMBEDDED = ("pages", "categories", "drawings", "tokens")
_COLLAPSE = 5   # more documents than this in one write: one summary line

# How change records name documents that have no name field, such as
# Drawings. A feature appends a function that returns a name for the
# documents it recognises and None for the rest.
NAMERS: list[Callable[[dict], str | None]] = []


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


class Documents:
    def __init__(self, connection: Connection):
        self.connection = connection
        # dry_run: describe writes in self.changes but do not send them.
        self.dry_run = False
        self.changes: list[str] = []
        self._known: dict[str, dict] = {}   # documents read so far, by id

    def get(self, doc_type: str, query: dict | None = None, pack: str | None = None) -> list[dict]:
        operation: dict = {"query": query or {}}
        if pack is not None:
            operation["pack"] = pack
        r = self.connection.send({"type": doc_type, "action": "get", "operation": operation})
        docs = r.get("result", [])
        self._remember(docs)
        return docs

    # parent is the uuid of the document that holds embedded ones, such as
    # "JournalEntry.<id>" for pages or "Scene.<id>" for drawings.

    def create(self, doc_type: str, data: list[dict], parent: str | None = None) -> list[dict]:
        """Create documents; returns them as created ("(new)" ids on a dry run)."""
        return self._write(doc_type, "create", {"data": data}, parent)

    def update(self, doc_type: str, updates: list[dict], parent: str | None = None) -> list[dict]:
        """Apply partial updates, each with an _id; returns the whole resulting
        documents. Updates that would change nothing are not sent."""
        return self._write(doc_type, "update", {"updates": updates}, parent)

    def delete(self, doc_type: str, ids: list[str], parent: str | None = None) -> list[str]:
        """Delete documents by id; returns the ids."""
        return self._write(doc_type, "delete", {"ids": ids}, parent)

    def _write(self, doc_type: str, action: str, op: dict, parent: str | None) -> list:
        """Record the write in self.changes (see _record), then send it,
        unless it changes nothing or this is a dry run."""
        if parent is not None:
            op["parentUuid"] = parent
        kind = _KIND.get(doc_type, doc_type)
        if action == "update":
            given = op["updates"]
            op["updates"] = [u for u in given if self._changed_paths(u) != []]
            if not op["updates"]:
                if len(given) == 1:
                    self.changes.append(self._record("unchanged", kind, self._known[given[0]["_id"]]))
                return [self._known[u["_id"]] for u in given]
        self.changes += self._records(kind, action, op)
        if self.dry_run:
            if action == "create":
                return [d | {"_id": "(new)"} for d in op["data"]]
            if action == "delete":
                return op["ids"]
            return [_merge(self._known.get(u["_id"], {}), u) for u in op["updates"]]
        r = _own_result(self.connection.send(
            {"type": doc_type, "action": action, "operation": op}), doc_type, action)
        if action != "update":
            return r["result"]
        # Foundry returns only the diff; report the whole resulting document.
        docs = [_merge(self._known.get(u["_id"], {}), u) for u in op["updates"]]
        for doc in docs:
            if doc["_id"] in self._known:
                self._known[doc["_id"]] = doc
        return docs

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
    #    "fields": {"players": ["inherit", "observer"], "text.content": [{"chars": 14}, {"chars": 69}]}}
    # More than _COLLAPSE documents in one write become one record with
    # "count" plus "first"/"last" names, or for updates the changed "fields" paths.

    def _name(self, doc: dict) -> str | None:
        if "name" in doc:
            return doc["name"]
        return next((n for namer in NAMERS if (n := namer(doc)) is not None), None)

    def _field_value(self, path: str, v):
        """A value as an agent wants to read it: player levels as words, names for ids
        of documents read before, and a length instead of long text. A name is
        always shown as it is: a rename must read as the names themselves."""
        if v is _MISSING:
            return None
        if path == "name":
            return v
        if path == "ownership.default":
            return LEVELS.get(v, v)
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
                ("players" if path == "ownership.default" else path):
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


def _own_result(reply: dict, doc_type: str, action: str) -> dict:
    """The reply to the write itself. A write with side effects (deleting a
    folder moves its contents out) is answered with {"results": [...]}, one
    per document type changed; the side effects are marked sideEffect."""
    if "results" not in reply:
        return reply
    return next(r for r in reply["results"]
                if r["type"] == doc_type and r["action"] == action and not r.get("sideEffect"))
