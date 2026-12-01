
from foundry_cli import journal as journals


def test_upsert_idempotent(client, journal):
    r1 = journals.category_upsert(client, journal, "Settlements")
    r2 = journals.category_upsert(client, journal, "Settlements")
    assert r1["_id"] == r2["_id"]
    dupes = [c for c in journals.category_list(client, journal) if c["name"] == "Settlements"]
    assert len(dupes) == 1


def test_delete(client, journal):
    journals.category_upsert(client, journal, "ToDelete")
    assert journals.category_delete(client, journal, "ToDelete") is True
    assert not any(c["name"] == "ToDelete" for c in journals.category_list(client, journal))


def test_delete_not_found(client, journal):
    assert journals.category_delete(client, journal, "_nonexistent") is False
