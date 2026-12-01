import uuid

import pytest

from foundry_cli import journal as journals


def test_upsert_creates(client, journal):
    names = [e["name"] for e in journals.list_(client)]
    assert journal in names


def test_upsert_idempotent(client, journal):
    r1 = journals.upsert(client, journal, folder=None, public=False)
    r2 = journals.upsert(client, journal, folder=None, public=False)
    assert r1["_id"] == r2["_id"]
    dupes = [e for e in journals.list_(client) if e["name"] == journal]
    assert len(dupes) == 1


def test_upsert_public(client, journal):
    r = journals.upsert(client, journal, folder=None, public=True)
    assert r["ownership"]["default"] == 2  # OBSERVER


def test_upsert_private(client, journal):
    r = journals.upsert(client, journal, folder=None, public=False)
    # Foundry omits ownership when it's the default (NONE=0)
    assert r.get("ownership", {}).get("default", 0) == 0


def test_delete(client):
    name = f"_pytest_{uuid.uuid4().hex[:8]}"
    journals.upsert(client, name, folder=None, public=False)
    assert journals.delete(client, name) is True
    assert not any(e["name"] == name for e in journals.list_(client))


def test_delete_not_found(client):
    assert journals.delete(client, "_pytest_nonexistent_xyz") is False


def test_list_includes_created(client, journal):
    entries = journals.list_(client)
    assert any(e["name"] == journal for e in entries)
