"""--dry-run and the change records every write returns, against the Docker test instance."""

import json

from click.testing import CliRunner

import foundry
from test_hexmap import _setup, scene  # noqa: F401  (scene is a fixture)


def _run(*args: str):
    r = CliRunner().invoke(foundry.cli, list(args))
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


def _upsert(journal: str, *extra: str):
    return _run("journal", "page", "upsert", "--journal", journal, "--title", "Grimlash",
                "--content", "<p>orc</p>", *extra)


def test_page_upsert_dry_run_writes_nothing(client, journal):
    out = _upsert(journal, "--dry-run")
    assert out == {"dry_run": True,
                   "changes": [{"action": "create", "kind": "page", "name": "Grimlash"}]}
    assert client.page_list(journal) == []


def test_page_upsert_returns_changes_and_state(client, journal):
    client.category_upsert(journal, "NPCs")
    out = _upsert(journal, "--category", "NPCs")
    assert out["changes"][0]["action"] == "create"
    state = out["state"]
    assert state | {"id": None, "sort": None} == {
        "id": None, "name": "Grimlash", "type": "text", "category": "NPCs",
        "level": 1, "access": "inherit", "sort": None}

    out = _upsert(journal, "--category", "NPCs")
    assert out["changes"] == [{"action": "unchanged", "kind": "page", "id": state["id"],
                               "name": "Grimlash"}]

    change = {"action": "update", "kind": "page", "id": state["id"], "name": "Grimlash",
              "fields": {"access": ["inherit", "observer"]}}
    out = _upsert(journal, "--category", "NPCs", "--public", "--dry-run")
    assert out == {"dry_run": True, "changes": [change]}
    assert client.page_list(journal)[0]["ownership"]["default"] == -1

    out = _upsert(journal, "--category", "NPCs", "--public")
    assert out["changes"] == [change]
    assert out["state"]["access"] == "observer"


def test_long_text_shows_as_a_length(client, journal):
    client.page_upsert(journal, "Lore", None, 1, False, "<p>short</p>")
    long = "<p>" + "x" * 100 + "</p>"
    out = _run("journal", "page", "upsert", "--journal", journal, "--title", "Lore",
               "--content", long, "--dry-run")
    assert out["changes"][0]["fields"] == {"text.content": ["<p>short</p>", {"chars": len(long)}]}


def test_table_format_words_the_changes(client, journal):
    client.category_upsert(journal, "NPCs")
    page = client.page_upsert(journal, "Grimlash", "NPCs", 1, False, "<p>orc</p>")
    r = CliRunner().invoke(foundry.cli, [
        "journal", "page", "upsert", "--journal", journal, "--title", "Grimlash",
        "--category", "NPCs", "--level", "2", "--content", "<p>orc</p>", "--format", "table"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[0] == f'updated page "Grimlash" ({page["_id"]}): title.level 1 -> 2'
    assert lines[1].split() == ["ID", "NAME", "TYPE", "CATEGORY", "LEVEL", "ACCESS", "SORT"]

    r = CliRunner().invoke(foundry.cli, [
        "journal", "page", "delete", "--journal", journal, "--title", "Grimlash",
        "--dry-run", "--format", "table"])
    assert r.output.splitlines() == [f'would delete page "Grimlash" ({page["_id"]})']


def test_delete_has_no_prompt_and_a_dry_run(client, journal):
    client.page_upsert(journal, "Doomed", None, 1, False, "<p>x</p>")
    out = _run("journal", "page", "delete", "--journal", journal, "--title", "Doomed", "--dry-run")
    assert out["changes"][0] | {"id": None} == {
        "action": "delete", "kind": "page", "name": "Doomed", "id": None}
    assert [p["name"] for p in client.page_list(journal)] == ["Doomed"]

    out = _run("journal", "page", "delete", "--journal", journal, "--title", "Doomed")
    assert out["changes"][0]["action"] == "delete"
    assert client.page_list(journal) == []


def test_hexmap_label_dry_run(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "label", "0816", "Wormden Keep", "--scene", scene, "--dry-run")
    assert out["changes"] == [{"action": "create", "kind": "drawing", "name": "label 0816"}]
    assert client.hexmap_list(scene) == []

    client.hexmap_label(scene, "0816", "Wormden Keep", None, None)
    out = _run("hexmap", "label", "0816", "--public", "--scene", scene, "--dry-run")
    assert out["changes"][0]["fields"] == {"hidden": [True, False]}


def test_hexmap_numbers_dry_run_is_one_record(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "numbers", "--scene", scene, "--dry-run")
    assert out["changes"] == [{"action": "create", "kind": "drawing", "count": 170,
                               "first": "number 0101", "last": "number 1017"}]


def test_hexmap_label_returns_change_and_state(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "label", "0816", "Wormden Keep", "--scene", scene)
    assert out["changes"] == [{"action": "create", "kind": "drawing", "name": "label 0816"}]
    assert out["state"] | {"_id": None} == {
        "hex": "0816", "text": "Wormden Keep", "hidden": True, "_id": None}
