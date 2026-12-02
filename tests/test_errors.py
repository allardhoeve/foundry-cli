import click
import pytest
import requests
from conftest import make_cfg, refuse_remote

from foundry_cli.connection import Connection
from foundry_cli.documents import Documents


@pytest.mark.parametrize("url", [
    "http://localhost:30001", "http://127.0.0.1:30001", "http://[::1]:30001",
])
def test_tests_run_against_local_foundry(url):
    refuse_remote(url)


@pytest.mark.parametrize("url", [
    "", "https://foundry.example.com", "http://192.168.1.10:30000",
    "http://localhost.example.com",
])
def test_tests_refuse_remote_foundry(url):
    with pytest.raises(pytest.UsageError, match="Refusing"):
        refuse_remote(url)


def test_wrong_world(client):
    with pytest.raises(click.ClickException, match="wrong-world-xyz"):
        Connection(make_cfg(world="wrong-world-xyz")).connect()


def test_bad_password(client):
    # Not yet the clear message CLAUDE.md promises; Foundry answers 401.
    with pytest.raises(requests.HTTPError, match="401"):
        Connection(make_cfg(gm_password="definitely-wrong")).connect()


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


def test_http_timeout_is_a_clear_error(monkeypatch, hung_foundry):
    monkeypatch.setattr(Connection, "HTTP_TIMEOUT", 0.5)
    with pytest.raises(click.ClickException, match="did not answer.*safe to retry"):
        Connection(make_cfg(url=hung_foundry)).connect()
