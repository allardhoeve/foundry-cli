import json

import click
import pytest

from foundry_cli import journal as journals


def test_upsert_idempotent(client, journal):
    r1 = journals.page_upsert(client, journal, "Overview", content="<p>v1</p>")
    r2 = journals.page_upsert(client, journal, "Overview", content="<p>v2</p>")
    assert r1["_id"] == r2["_id"]
    dupes = [p for p in journals.page_list(client, journal) if p["name"] == "Overview"]
    assert len(dupes) == 1


def test_upsert_missing_category_hint(client, journal):
    with pytest.raises(click.ClickException) as exc_info:
        journals.page_upsert(client, journal, "X", category="NoSuchCat", content="<p>x</p>")
    assert "category upsert" in exc_info.value.format_message()


def test_delete(client, journal):
    journals.page_upsert(client, journal, "ToDelete", content="<p>bye</p>")
    assert journals.page_delete(client, journal, "ToDelete") is True
    assert not any(p["name"] == "ToDelete" for p in journals.page_list(client, journal))


def test_delete_not_found(client, journal):
    assert journals.page_delete(client, journal, "_nonexistent") is False


def test_list_prints_a_compact_json_summary(client, journal):
    import json

    from click.testing import CliRunner

    import foundry

    journals.category_upsert(client, journal, "NPCs")
    journals.page_upsert(client, journal, "Grimlash", category="NPCs", level=2, content="<p>orc</p>")
    runner = CliRunner()
    r = runner.invoke(foundry.cli, ["journal", "page", "list", "--journal", journal])
    assert r.exit_code == 0, r.output
    [page] = json.loads(r.output)
    assert page | {"id": None, "sort": None} == {
        "id": None, "name": "Grimlash", "type": "text", "category": "NPCs",
        "level": 2, "players": "inherit", "sort": None}

    r = runner.invoke(foundry.cli, ["journal", "page", "list", "--journal", journal, "--full"])
    assert r.exit_code == 0, r.output
    assert "<p>orc</p>" in json.loads(r.output)[0]["text"]["content"]

    r = runner.invoke(foundry.cli, ["journal", "list"])
    entry = next(j for j in json.loads(r.output) if j["name"] == journal)
    assert (entry["players"], entry["pages"], entry["categories"]) == ("none", 1, 1)


def test_show_prints_one_page_with_content(client, journal):
    import json

    from click.testing import CliRunner

    import foundry

    journals.page_upsert(client, journal, "Grimlash", content="<p>orc</p>")
    journals.page_upsert(client, journal, "Other", content="<p>x</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "show", "--journal", journal,
                                         "--title", "Grimlash"])
    assert r.exit_code == 0, r.output
    page = json.loads(r.output)
    assert (page["name"], page["content"], page["players"]) == ("Grimlash", "<p>orc</p>", "inherit")

    r = CliRunner().invoke(foundry.cli, ["journal", "page", "show", "--journal", journal,
                                         "--title", "Nobody"])
    assert r.exit_code == 1 and "not found" in r.output


def test_reorder_takes_repeated_titles(client, journal):
    from click.testing import CliRunner

    import foundry

    for t in ("A", "B", "C"):
        journals.page_upsert(client, journal, t, content=f"<p>{t}</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "reorder", "--journal", journal,
                                         "--title", "C", "--title", "A", "--title", "B"])
    assert r.exit_code == 0, r.output
    order = [p["name"] for p in sorted(journals.page_list(client, journal), key=lambda p: p["sort"])]
    assert order == ["C", "A", "B"]


def test_upsert_needs_exactly_one_content_source(tmp_path):
    from click.testing import CliRunner

    import foundry

    base = ["journal", "page", "upsert", "--journal", "J", "--title", "T"]
    f = tmp_path / "p.html"
    f.write_text("<p>x</p>")
    for extra in ([], ["--content", "<p>x</p>", "--content-file", str(f)], ["--content", "  "]):
        r = CliRunner().invoke(foundry.cli, base + extra, input="<p>piped</p>")
        assert r.exit_code == 2, r.output


def _order(client, journal):
    return [p["name"] for p in sorted(journals.page_list(client, journal), key=lambda p: p["sort"])]


def test_update_keeps_every_field_it_is_not_given(client, journal):
    journals.category_upsert(client, journal, "NPCs")
    journals.page_upsert(client, journal, "Grimlash", category="NPCs", level=2,
                         players="observer", content="<p>orc</p>")
    page = journals.page_upsert(client, journal, "Grimlash", content="<p>orc chief</p>")
    assert (page["_category_name"], page["title"]["level"], page["ownership"]["default"],
            page["text"]["content"]) == ("NPCs", 2, 2, "<p>orc chief</p>")

    # Metadata only: the content stays.
    page = journals.page_upsert(client, journal, "Grimlash", players="inherit")
    assert (page["ownership"]["default"], page["text"]["content"]) == (-1, "<p>orc chief</p>")
    [p] = journals.page_list(client, journal)
    assert (p["_category_name"], p["title"]["level"], p["text"]["content"]) == (
        "NPCs", 2, "<p>orc chief</p>")


def test_category_is_cleared_only_when_asked(client, journal):
    journals.category_upsert(client, journal, "NPCs")
    journals.page_upsert(client, journal, "Grimlash", category="NPCs", content="<p>orc</p>")
    journals.page_upsert(client, journal, "Grimlash", content="<p>orc</p>")
    assert journals.page_list(client, journal)[0]["_category_name"] == "NPCs"
    page = journals.page_upsert(client, journal, "Grimlash", category="")
    assert page["_category_name"] == ""
    assert not journals.page_list(client, journal)[0].get("category")


def test_create_needs_content(client, journal):
    with pytest.raises(click.ClickException) as exc_info:
        journals.page_upsert(client, journal, "Empty", level=2)
    assert "content" in exc_info.value.format_message()
    assert journals.page_list(client, journal) == []


def test_new_pages_go_last_and_updates_keep_their_place(client, journal):
    journals.category_upsert(client, journal, "NPCs")
    for t in ("A", "B", "C"):
        journals.page_upsert(client, journal, t, category="NPCs", content=f"<p>{t}</p>")
    assert _order(client, journal) == ["A", "B", "C"]
    journals.page_upsert(client, journal, "A", content="<p>A2</p>")
    assert _order(client, journal) == ["A", "B", "C"]
    # --before without --category places the page among its own category.
    journals.page_upsert(client, journal, "C", before="A")
    assert _order(client, journal) == ["C", "A", "B"]


def test_upsert_players_option_and_public_alias(client, journal):
    from click.testing import CliRunner

    import foundry

    def run(*extra):
        r = CliRunner().invoke(foundry.cli, ["journal", "page", "upsert", "--journal", journal,
                                             "--title", "Grimlash", *extra])
        return r.exit_code, (json.loads(r.output)["state"] if r.exit_code == 0 else r.output)

    code, state = run("--content", "<p>orc</p>", "--players", "limited")
    assert (code, state["players"]) == (0, "limited")
    code, state = run("--level", "3")
    assert (code, state["players"], state["level"]) == (0, "limited", 3)
    code, state = run("--public")
    assert (code, state["players"]) == (0, "observer")
    assert run("--public", "--players", "none")[0] == 2
    assert run("--category", "X", "--no-category")[0] == 2
    assert run()[0] == 2    # nothing to change


def test_rename_keeps_the_id_so_links_keep_working(client, journal):
    from click.testing import CliRunner

    import foundry

    jid = next(j["_id"] for j in journals.list_(client) if j["name"] == journal)
    old = journals.page_upsert(client, journal, "Rename Me (1)", content="<p>lighthouse</p>")
    link = f"<p>@UUID[JournalEntry.{jid}.JournalEntryPage.{old['_id']}]</p>"
    journals.page_upsert(client, journal, "Linker", content=link)

    def run(*extra):
        return CliRunner().invoke(foundry.cli, ["journal", "page", "upsert", "--journal", journal,
                                                "--title", "Rename Me (1)", *extra])

    r = run("--rename", "Rename Me", "--dry-run")
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["changes"] == [
        {"action": "update", "kind": "page", "id": old["_id"], "name": "Rename Me (1)",
         "fields": {"name": ["Rename Me (1)", "Rename Me"]}}]
    assert {p["name"] for p in journals.page_list(client, journal)} == {"Rename Me (1)", "Linker"}

    r = run("--rename", "Rename Me")
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["state"]["id"] == old["_id"]
    pages = {p["name"]: p for p in journals.page_list(client, journal)}
    assert set(pages) == {"Rename Me", "Linker"}
    assert pages["Rename Me"]["_id"] == old["_id"]
    assert pages["Rename Me"]["text"]["content"] == "<p>lighthouse</p>"
    assert pages["Linker"]["text"]["content"] == link


def test_rename_refuses_a_missing_page_or_a_taken_title(client, journal):
    journals.page_upsert(client, journal, "A", content="<p>a</p>")
    journals.page_upsert(client, journal, "B", content="<p>b</p>")
    with pytest.raises(click.ClickException, match="(?s)never creates.*page list"):
        journals.page_upsert(client, journal, "Nobody", rename="C", content="<p>c</p>")
    with pytest.raises(click.ClickException, match="(?s)already taken.*--rename"):
        journals.page_upsert(client, journal, "A", rename="B")
    assert sorted(p["name"] for p in journals.page_list(client, journal)) == ["A", "B"]
    # Renaming to its own title changes nothing.
    assert journals.page_upsert(client, journal, "A", rename="A")["name"] == "A"


def test_rename_shows_long_titles_in_full(client, journal):
    from click.testing import CliRunner

    import foundry

    old, new = "The Saltmarket - Artisan Quarter and Docks", "The Saltmarket - Market Quarter and Docks"
    journals.page_upsert(client, journal, old, content="<p>x</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "upsert", "--journal", journal,
                                         "--title", old, "--rename", new, "--dry-run"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["changes"][0]["fields"] == {"name": [old, new]}
