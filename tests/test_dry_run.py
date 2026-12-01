"""--dry-run and the change report that every write prints, against the Docker test instance."""

import json

from click.testing import CliRunner

import foundry
from test_hexmap import _setup, scene  # noqa: F401  (scene is a fixture)


def _run(*args: str) -> list[str]:
    r = CliRunner().invoke(foundry.cli, list(args))
    assert r.exit_code == 0, r.output
    return r.output.splitlines()


def _state(lines: list[str]) -> dict:
    assert lines[-1].startswith("state ")
    return json.loads(lines[-1].removeprefix("state "))


def test_page_upsert_dry_run_writes_nothing(client, journal):
    out = _run("journal", "page", "upsert", "--journal", journal, "--title", "Overview",
               "--content", "<p>hi</p>", "--dry-run")
    assert out == ['would create page "Overview"']
    assert client.page_list(journal) == []


def test_page_upsert_reports_changes_and_state(client, journal):
    client.category_upsert(journal, "NPCs")
    args = ["journal", "page", "upsert", "--journal", journal, "--title", "Grimlash",
            "--category", "NPCs", "--content", "<p>orc</p>"]
    out = _run(*args)
    assert out[0] == 'created page "Grimlash"'
    state = _state(out)
    assert state | {"id": None, "sort": None} == {
        "id": None, "name": "Grimlash", "type": "text", "category": "NPCs",
        "level": 1, "access": "inherit", "sort": None}

    out = _run(*args)
    assert out[0] == f'unchanged page "Grimlash" ({state["id"]})'

    out = _run(*args, "--public", "--dry-run")
    assert out == [f'would update page "Grimlash" ({state["id"]}): access inherit -> observer']
    assert client.page_list(journal)[0]["ownership"]["default"] == -1

    out = _run(*args, "--public")
    assert out[0] == f'updated page "Grimlash" ({state["id"]}): access inherit -> observer'
    assert _state(out)["access"] == "observer"


def test_long_text_changes_are_summarised(client, journal):
    client.page_upsert(journal, "Lore", None, 1, False, "<p>short</p>")
    long = "<p>" + "x" * 100 + "</p>"
    out = _run("journal", "page", "upsert", "--journal", journal, "--title", "Lore",
               "--content", long, "--dry-run")
    assert out[0].endswith(f"text.content changed (12 -> {len(long)} chars)")


def test_delete_has_no_prompt_and_a_dry_run(client, journal):
    client.page_upsert(journal, "Doomed", None, 1, False, "<p>x</p>")
    out = _run("journal", "page", "delete", "--journal", journal, "--title", "Doomed", "--dry-run")
    assert out[0].startswith('would delete page "Doomed" (')
    assert [p["name"] for p in client.page_list(journal)] == ["Doomed"]

    out = _run("journal", "page", "delete", "--journal", journal, "--title", "Doomed")
    assert out[0].startswith('deleted page "Doomed" (')
    assert client.page_list(journal) == []


def test_hexmap_label_dry_run(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "label", "0816", "Wormden Keep", "--scene", scene, "--dry-run")
    assert out == ["would create drawing label 0816"]
    assert client.hexmap_list(scene) == []

    client.hexmap_label(scene, "0816", "Wormden Keep", None, None)
    out = _run("hexmap", "label", "0816", "--public", "--scene", scene, "--dry-run")
    assert out[0].startswith("would update drawing label 0816 (")
    assert out[0].endswith("hidden true -> false")


def test_hexmap_numbers_dry_run_is_one_line(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "numbers", "--scene", scene, "--dry-run")
    assert out == ["would create 170 drawings: number 0101 ... number 1017"]


def test_hexmap_label_reports_change_and_state(client, scene):  # noqa: F811
    _setup(client, scene)
    out = _run("hexmap", "label", "0816", "Wormden Keep", "--scene", scene)
    assert out[0] == "created drawing label 0816"
    assert _state(out) | {"_id": None} == {
        "hex": "0816", "text": "Wormden Keep", "hidden": True, "_id": None}
