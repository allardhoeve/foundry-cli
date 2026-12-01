"""Duplicate names: a name that matches several documents fails with the
candidates and their ids, and the id picks one (issue #4)."""

import json
import uuid

import pytest
from click.testing import CliRunner

import foundry


def run(*args):
    return CliRunner().invoke(foundry.cli, list(args))


def failed_with_candidates(r, *ids):
    assert r.exit_code == 1, r.output
    assert all(i in r.output for i in ids), r.output
    assert "id" in r.output


def ok(r):
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


@pytest.fixture
def twins(client):
    """Two journals with the same name; the first holds two pages titled
    'Twin', two categories named 'Dup' and a page 'Single'."""
    name = f"_pytest_dup_{uuid.uuid4().hex[:8]}"
    a, b = client.create("JournalEntry", [{"name": name}, {"name": name}])
    parent = f"JournalEntry.{a['_id']}"
    c1, c2 = client.create("JournalEntryCategory", [{"name": "Dup"}, {"name": "Dup"}],
                           parent=parent)
    created = client.create("JournalEntryPage", [
        {"name": "Twin", "type": "text", "text": {"content": "<p>one</p>"}, "sort": 100000},
        {"name": "Twin", "type": "text", "text": {"content": "<p>two</p>"}, "sort": 200000},
        {"name": "Single", "type": "text", "text": {"content": "<p>s</p>"}, "sort": 300000},
    ], parent=parent)
    # Foundry need not return them in the order given.
    p1, p2, single = sorted(created, key=lambda p: p["sort"])
    yield {"name": name, "a": a["_id"], "b": b["_id"], "cats": (c1["_id"], c2["_id"]),
           "pages": (p1["_id"], p2["_id"]), "single": single["_id"]}
    left = {j["_id"] for j in client.get("JournalEntry")}
    client.delete("JournalEntry", [i for i in (a["_id"], b["_id"]) if i in left])


# ── journals ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cmd", [
    ["journal", "upsert", "--players", "observer", "--title"],
    ["journal", "delete", "--title"],
    ["journal", "category", "list", "--journal"],
    ["journal", "category", "upsert", "--name", "X", "--journal"],
    ["journal", "category", "delete", "--name", "X", "--journal"],
    ["journal", "page", "list", "--journal"],
    ["journal", "page", "show", "--title", "Single", "--journal"],
    ["journal", "page", "upsert", "--title", "New", "--content", "<p>x</p>", "--journal"],
    ["journal", "page", "delete", "--title", "Single", "--journal"],
    ["journal", "page", "reorder", "--title", "Single", "--journal"],
])
def test_ambiguous_journal_fails_with_the_candidates(client, twins, cmd):
    failed_with_candidates(run(*cmd, twins["name"]), twins["a"], twins["b"])
    # Nothing was written.
    assert len([j for j in client.get("JournalEntry") if j["name"] == twins["name"]]) == 2
    assert not any(p["name"] == "New" for j in client.get("JournalEntry")
                   if j["name"] == twins["name"] for p in j.get("pages", []))


def test_journal_id_picks_one(client, twins):
    pages = ok(run("journal", "page", "list", "--journal", twins["a"]))
    assert {p["name"] for p in pages} == {"Twin", "Single"}
    assert ok(run("journal", "page", "list", "--journal", twins["b"])) == []

    state = ok(run("journal", "upsert", "--title", twins["b"], "--players", "observer"))["state"]
    assert (state["id"], state["name"], state["players"]) == (twins["b"], twins["name"], "observer")

    ok(run("journal", "delete", "--title", twins["b"]))
    left = [j["_id"] for j in client.get("JournalEntry") if j["name"] == twins["name"]]
    assert left == [twins["a"]]


def test_ambiguous_folder_fails_with_the_candidates(client, journal):
    name = f"_pytest_dupfolder_{uuid.uuid4().hex[:8]}"
    f1, f2 = client.create("Folder", [{"name": name, "type": "JournalEntry"},
                                      {"name": name, "type": "JournalEntry"}])
    try:
        failed_with_candidates(run("journal", "upsert", "--title", journal, "--folder", name),
                               f1["_id"], f2["_id"])
        state = ok(run("journal", "upsert", "--title", journal, "--folder", f2["_id"]))["state"]
        assert state["folder"] == f2["_id"]
    finally:
        client.delete("Folder", [f1["_id"], f2["_id"]])


# ── pages ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cmd", [
    ["journal", "page", "show", "--title", "Twin"],
    ["journal", "page", "upsert", "--title", "Twin", "--level", "2"],
    ["journal", "page", "delete", "--title", "Twin"],
    ["journal", "page", "reorder", "--title", "Single", "--title", "Twin"],
    ["journal", "page", "upsert", "--title", "Single", "--before", "Twin"],
    ["journal", "page", "upsert", "--title", "Single", "--after", "Twin"],
])
def test_ambiguous_page_fails_with_the_candidates(client, twins, cmd):
    failed_with_candidates(run(*cmd, "--journal", twins["a"]), *twins["pages"])
    pages = next(j for j in client.get("JournalEntry") if j["_id"] == twins["a"])["pages"]
    assert [p["name"] for p in sorted(pages, key=lambda p: p["sort"])] == ["Twin", "Twin", "Single"]
    assert all(p.get("title", {}).get("level", 1) == 1 for p in pages)


def test_page_id_picks_one(client, twins):
    p1, p2 = twins["pages"]
    page = ok(run("journal", "page", "show", "--journal", twins["a"], "--title", p2))
    assert (page["id"], page["content"]) == (p2, "<p>two</p>")

    state = ok(run("journal", "page", "upsert", "--journal", twins["a"],
                   "--title", p2, "--level", "2"))["state"]
    assert (state["id"], state["name"], state["level"]) == (p2, "Twin", 2)

    state = ok(run("journal", "page", "upsert", "--journal", twins["a"],
                   "--title", "Single", "--before", p1))["state"]
    ok(run("journal", "page", "reorder", "--journal", twins["a"],
           "--title", p2, "--title", "Single", "--title", p1))
    pages = ok(run("journal", "page", "list", "--journal", twins["a"]))
    assert [p["id"] for p in sorted(pages, key=lambda p: p["sort"])] == [p2, twins["single"], p1]

    ok(run("journal", "page", "delete", "--journal", twins["a"], "--title", p1))
    pages = ok(run("journal", "page", "list", "--journal", twins["a"]))
    assert sorted(p["id"] for p in pages) == sorted([p2, twins["single"]])


def test_unknown_id_is_not_found(twins):
    r = run("journal", "page", "show", "--journal", twins["a"], "--title", "a" * 16)
    assert r.exit_code == 1 and "not found" in r.output


# ── categories ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cmd", [
    ["journal", "category", "upsert", "--name", "Dup"],
    ["journal", "category", "delete", "--name", "Dup"],
    ["journal", "page", "upsert", "--title", "Single", "--category", "Dup"],
])
def test_ambiguous_category_fails_with_the_candidates(client, twins, cmd):
    failed_with_candidates(run(*cmd, "--journal", twins["a"]), *twins["cats"])
    j = next(j for j in client.get("JournalEntry") if j["_id"] == twins["a"])
    assert len(j["categories"]) == 2
    assert all(p.get("category") is None for p in j["pages"])


def test_category_id_picks_one(client, twins):
    c1, c2 = twins["cats"]
    state = ok(run("journal", "page", "upsert", "--journal", twins["a"],
                   "--title", "Single", "--category", c2))["state"]
    assert state["category"] == "Dup"
    ok(run("journal", "category", "delete", "--journal", twins["a"], "--name", c1))
    cats = ok(run("journal", "category", "list", "--journal", twins["a"]))
    assert [c["id"] for c in cats] == [c2]


# ── scenes ────────────────────────────────────────────────────────────────


def test_ambiguous_scene_fails_with_the_candidates(client):
    name = f"_pytest_dupscene_{uuid.uuid4().hex[:8]}"
    s1, s2 = client.create("Scene", [{"name": name, "grid": {"type": 2, "size": 100}}] * 2)
    try:
        failed_with_candidates(run("hexmap", "list", "--scene", name), s1["_id"], s2["_id"])
        assert ok(run("hexmap", "list", "--scene", s2["_id"])) == []
    finally:
        client.delete("Scene", [s1["_id"], s2["_id"]])


# ── actors ────────────────────────────────────────────────────────────────


def test_ambiguous_actor_fails_with_the_candidates(client):
    name = f"_pytest_dupactor_{uuid.uuid4().hex[:8]}"
    a1, a2 = client.create("Actor", [{"name": name, "type": "Player"}] * 2)
    try:
        failed_with_candidates(run("actor", "show", "--name", name), a1["_id"], a2["_id"])
        [shown] = ok(run("actor", "show", "--name", a2["_id"]))
        assert shown["name"] == name
    finally:
        client.delete("Actor", [a1["_id"], a2["_id"]])
