import os

import click
import pytest
from conftest import make_cfg

from foundry_cli import journal as journals
from foundry_cli.connection import Connection
from foundry_cli.documents import Documents


def test_wrong_world(client):
    with pytest.raises(click.ClickException, match="wrong-world-xyz"):
        Connection(make_cfg(world="wrong-world-xyz")).connect()


def test_bad_password(client):
    with pytest.raises(Exception):
        Connection(make_cfg(gm_password="definitely-wrong")).connect()


def test_journal_not_found(client):
    with pytest.raises(click.ClickException, match="not found"):
        journals.page_list(client, "_pytest_no_such_journal")



def _flaky_connect(monkeypatch, failures: int = 0, fail_on: set[int] = frozenset()):
    """Make the first `failures` Socket.io connects (or the calls numbered in
    `fail_on`) fail like a missed handshake; record backoff sleeps instead of
    sleeping."""
    import socketio

    from foundry_cli import connection
    orig = socketio.Client.connect
    calls, sleeps = [0], []

    def connect(self, *a, **k):
        calls[0] += 1
        if calls[0] <= failures or calls[0] in fail_on:
            raise socketio.exceptions.ConnectionError(
                "One or more namespaces failed to connect: ")
        return orig(self, *a, **k)

    monkeypatch.setattr(socketio.Client, "connect", connect)
    monkeypatch.setattr(connection.time, "sleep", sleeps.append)
    return calls, sleeps


def test_connect_retries_with_exponential_backoff(client, monkeypatch):
    calls, sleeps = _flaky_connect(monkeypatch, failures=3)
    conn = Connection(make_cfg())
    conn.connect()
    conn.disconnect()
    assert calls[0] == 5          # 3 failures, then both connects succeed
    assert len(sleeps) == 3
    base = Connection._BACKOFF_BASE
    for n, slept in enumerate(sleeps):   # base * 2^n, plus up to 50% jitter
        assert base * 2 ** n <= slept <= base * 2 ** n * 1.5


def test_connect_gives_up_with_a_clear_retryable_error(client, monkeypatch):
    calls, sleeps = _flaky_connect(monkeypatch, failures=100)
    with pytest.raises(click.ClickException, match="safe to retry"):
        Connection(make_cfg()).connect()
    assert calls[0] == Connection._CONNECT_ATTEMPTS
    assert len(sleeps) == Connection._CONNECT_ATTEMPTS - 1


def test_both_connections_retry(client, monkeypatch):
    # Call 1: user lookup fails, call 2 succeeds; call 3: the session
    # connection (a reused Client) fails, call 4 succeeds.
    calls, sleeps = _flaky_connect(monkeypatch, fail_on={1, 3})
    fc = Documents(Connection(make_cfg()))
    fc.connection.connect()
    assert isinstance(fc.get("Scene"), list)
    fc.connection.disconnect()
    assert calls[0] == 4 and len(sleeps) == 2
