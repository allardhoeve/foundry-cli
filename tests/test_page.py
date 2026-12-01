import click
import pytest


def test_upsert_creates(client, journal):
    r = client.page_upsert(journal, "Overview", None, 1, False, "<p>Hello</p>")
    assert r["name"] == "Overview"
    assert "_id" in r


def test_upsert_idempotent(client, journal):
    r1 = client.page_upsert(journal, "Overview", None, 1, False, "<p>v1</p>")
    r2 = client.page_upsert(journal, "Overview", None, 1, False, "<p>v2</p>")
    assert r1["_id"] == r2["_id"]
    dupes = [p for p in client.page_list(journal) if p["name"] == "Overview"]
    assert len(dupes) == 1


def test_upsert_level(client, journal):
    r = client.page_upsert(journal, "Sub", None, 2, False, "<p>sub</p>")
    assert r["title"]["level"] == 2


def test_upsert_public(client, journal):
    r = client.page_upsert(journal, "Public", None, 1, True, "<p>pub</p>")
    assert r["ownership"]["default"] == 2  # OBSERVER


def test_upsert_inherit(client, journal):
    r = client.page_upsert(journal, "Private", None, 1, False, "<p>priv</p>")
    assert r["ownership"]["default"] == -1  # INHERIT — follows parent journal


def test_upsert_with_category(client, journal):
    client.category_upsert(journal, "NPCs")
    r = client.page_upsert(journal, "Grimlash", "NPCs", 1, False, "<p>orc</p>")
    assert r["name"] == "Grimlash"
    pages = client.page_list(journal)
    page = next(p for p in pages if p["name"] == "Grimlash")
    assert page["_category_name"] == "NPCs"


def test_upsert_missing_category(client, journal):
    with pytest.raises(click.ClickException, match="Category 'NoSuchCat' not found"):
        client.page_upsert(journal, "X", "NoSuchCat", 1, False, "<p>x</p>")


def test_upsert_missing_category_hint(client, journal):
    with pytest.raises(click.ClickException) as exc_info:
        client.page_upsert(journal, "X", "NoSuchCat", 1, False, "<p>x</p>")
    assert "category upsert" in exc_info.value.format_message()


def test_list_columns(client, journal):
    client.category_upsert(journal, "Places")
    client.page_upsert(journal, "Ravensmoor", "Places", 1, False, "<p>town</p>")
    pages = client.page_list(journal)
    page = next(p for p in pages if p["name"] == "Ravensmoor")
    assert page["_category_name"] == "Places"
    assert page["title"]["level"] == 1
    assert page["type"] == "text"


def test_delete(client, journal):
    client.page_upsert(journal, "ToDelete", None, 1, False, "<p>bye</p>")
    assert client.page_delete(journal, "ToDelete") is True
    assert not any(p["name"] == "ToDelete" for p in client.page_list(journal))


def test_delete_not_found(client, journal):
    assert client.page_delete(journal, "_nonexistent") is False


def test_list_prints_a_compact_json_summary(client, journal):
    import json
    from click.testing import CliRunner
    import foundry

    client.category_upsert(journal, "NPCs")
    client.page_upsert(journal, "Grimlash", "NPCs", 2, False, "<p>orc</p>")
    runner = CliRunner()
    r = runner.invoke(foundry.cli, ["journal", "page", "list", "--journal", journal])
    assert r.exit_code == 0, r.output
    [page] = json.loads(r.output)
    assert page | {"id": None, "sort": None} == {
        "id": None, "name": "Grimlash", "type": "text", "category": "NPCs",
        "level": 2, "access": "inherit", "sort": None}

    r = runner.invoke(foundry.cli, ["journal", "page", "list", "--journal", journal, "--full"])
    assert r.exit_code == 0, r.output
    assert "<p>orc</p>" in json.loads(r.output)[0]["text"]["content"]

    r = runner.invoke(foundry.cli, ["journal", "list"])
    entry = next(j for j in json.loads(r.output) if j["name"] == journal)
    assert (entry["access"], entry["pages"], entry["categories"]) == ("none", 1, 1)


def test_show_prints_one_page_with_content(client, journal):
    import json
    from click.testing import CliRunner
    import foundry

    client.page_upsert(journal, "Grimlash", None, 1, False, "<p>orc</p>")
    client.page_upsert(journal, "Other", None, 1, False, "<p>x</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "show", "--journal", journal,
                                         "--title", "Grimlash"])
    assert r.exit_code == 0, r.output
    page = json.loads(r.output)
    assert (page["name"], page["content"], page["access"]) == ("Grimlash", "<p>orc</p>", "inherit")

    r = CliRunner().invoke(foundry.cli, ["journal", "page", "show", "--journal", journal,
                                         "--title", "Nobody"])
    assert r.exit_code == 1 and "not found" in r.output


def test_reorder_takes_repeated_titles(client, journal):
    from click.testing import CliRunner
    import foundry

    for t in ("A", "B", "C"):
        client.page_upsert(journal, t, None, 1, False, f"<p>{t}</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "reorder", "--journal", journal,
                                         "--title", "C", "--title", "A", "--title", "B"])
    assert r.exit_code == 0, r.output
    order = [p["name"] for p in sorted(client.page_list(journal), key=lambda p: p["sort"])]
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


def test_table_is_for_people(client, journal):
    from click.testing import CliRunner
    import foundry

    client.category_upsert(journal, "NPCs")
    client.page_upsert(journal, "Grimlash", "NPCs", 2, False, "<p>orc</p>")
    r = CliRunner().invoke(foundry.cli, ["journal", "page", "list", "--journal", journal,
                                         "--format", "table"])
    assert r.exit_code == 0, r.output
    header, row = r.output.splitlines()
    assert header.split() == ["ID", "NAME", "TYPE", "CATEGORY", "LEVEL", "ACCESS", "SORT"]
    assert row.split()[1:6] == ["Grimlash", "text", "NPCs", "2", "inherit"]
