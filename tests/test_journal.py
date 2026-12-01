import json
import uuid

from foundry_cli import journal as journals


def test_upsert_creates(client, journal):
    names = [e["name"] for e in journals.list_(client)]
    assert journal in names


def test_upsert_idempotent(client, journal):
    r1 = journals.upsert(client, journal, folder=None)
    r2 = journals.upsert(client, journal, folder=None)
    assert r1["_id"] == r2["_id"]
    dupes = [e for e in journals.list_(client) if e["name"] == journal]
    assert len(dupes) == 1


def test_upsert_creates_private_and_keeps_players_it_is_not_given(client, journal):
    [j] = [e for e in journals.list_(client) if e["name"] == journal]
    # Foundry omits ownership when it's the default (NONE=0)
    assert j.get("ownership", {}).get("default", 0) == 0

    r = journals.upsert(client, journal, folder=None, players="observer")
    assert r["ownership"]["default"] == 2
    r = journals.upsert(client, journal, folder="_pytest_folder")
    assert r["ownership"]["default"] == 2
    r = journals.upsert(client, journal, folder=None, players="none")
    assert r["ownership"]["default"] == 0


def test_upsert_players_option(client, journal):
    from click.testing import CliRunner

    import foundry

    def run(*extra):
        return CliRunner().invoke(foundry.cli, ["journal", "upsert", "--title", journal, *extra])

    r = run("--public")
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["state"]["players"] == "observer"
    r = run("--players", "limited")
    assert json.loads(r.output)["state"]["players"] == "limited"
    assert run().exit_code == 0
    assert json.loads(run().output)["state"]["players"] == "limited"
    assert run("--players", "inherit").exit_code == 2        # journals have no parent
    assert run("--public", "--players", "none").exit_code == 2


def test_delete(client):
    name = f"_pytest_{uuid.uuid4().hex[:8]}"
    journals.upsert(client, name, folder=None)
    assert journals.delete(client, name) is True
    assert not any(e["name"] == name for e in journals.list_(client))


def test_delete_not_found(client):
    assert journals.delete(client, "_pytest_nonexistent_xyz") is False


def test_deleting_a_folder_that_holds_a_journal(client, journal):
    # Foundry moves the journal out as a side effect and answers with
    # {"results": [...]}, one per document type it changed.
    [f] = client.create("Folder", [{"name": f"{journal}_folder", "type": "JournalEntry"}])
    journals.upsert(client, journal, folder=f["_id"])
    assert client.delete("Folder", [f["_id"]]) == [f["_id"]]
    [j] = [e for e in journals.list_(client) if e["name"] == journal]
    assert j.get("folder") is None
