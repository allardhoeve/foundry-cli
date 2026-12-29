"""The connection to Foundry: config, login, world check, and send (documents)
and fetch (files), the only code that puts a request on the wire.

Credentials are loaded from .env (or env vars):
  FOUNDRY_URL, FOUNDRY_BASIC_USER, FOUNDRY_BASIC_PASS,
  FOUNDRY_WORLD, FOUNDRY_GM_USER, FOUNDRY_GM_PASSWORD
"""

import base64
import os
import random
import threading
import time
from pathlib import Path
from urllib.parse import quote

import click
import requests
import socketio
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")


# ── Config ─────────────────────────────────────────────────────────────────────

def load_config() -> dict:
    cfg = {
        "url":         os.getenv("FOUNDRY_URL", ""),
        "basic_user":  os.getenv("FOUNDRY_BASIC_USER", ""),
        "basic_pass":  os.getenv("FOUNDRY_BASIC_PASS", ""),
        "world":       os.getenv("FOUNDRY_WORLD", ""),
        "gm_user":     os.getenv("FOUNDRY_GM_USER", ""),
        "gm_password": os.getenv("FOUNDRY_GM_PASSWORD", ""),
    }
    missing = [k for k in ("url", "world", "gm_user") if not cfg[k]]
    if missing:
        raise click.ClickException(f"Missing config: {', '.join(missing)}. Check .env")
    return cfg



class Connection:
    # Seconds to wait for Foundry to answer an HTTP request. Login only reads
    # (the join POST starts a session, nothing in the world), so a timeout
    # there is always safe to retry.
    HTTP_TIMEOUT = 30

    def __init__(self, cfg: dict):
        self._url = cfg["url"].rstrip("/")
        self._basic = (cfg["basic_user"], cfg["basic_pass"])
        self._world = cfg["world"]
        self._gm_user = cfg["gm_user"]
        self._gm_password = cfg["gm_password"]

        self._connected = False

        self._http = requests.Session()
        if self._basic[0]:
            self._http.auth = self._basic

        self._sio = socketio.Client(logger=False, engineio_logger=False)
        self._ready = threading.Event()

        @self._sio.event
        def connect():
            self._ready.set()

    def _socket_headers(self) -> dict:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self._http.cookies.items())}
        if self._basic[0]:
            token = base64.b64encode(f"{self._basic[0]}:{self._basic[1]}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        try:
            return self._http.request(method, f"{self._url}{path}",
                                      timeout=self.HTTP_TIMEOUT, **kwargs)
        except requests.Timeout:
            raise click.ClickException(
                f"Foundry at {self._url} did not answer {method} {path} within "
                f"{self.HTTP_TIMEOUT}s. Nothing was written; it is safe to retry.") from None

    def _check_world(self):
        r = self._request("GET", "/api/status")
        r.raise_for_status()
        status = r.json()
        if not status.get("active"):
            raise click.ClickException("No world is active on this Foundry instance")
        active = status.get("world", "")
        if active != self._world:
            raise click.ClickException(
                f"Expected world '{self._world}' but '{active}' is active")

    # Each CLI process opens its own Socket.io connections, so many parallel
    # calls (e.g. MCP tools fired at once) can make Foundry miss a handshake.
    # Retry with exponential backoff plus jitter, so the retries spread out.
    _CONNECT_ATTEMPTS = 5
    _BACKOFF_BASE = 0.25   # seconds: ~0.25, 0.5, 1, 2 before attempts 2-5

    def _socket_connect(self, sio: socketio.Client) -> None:
        for attempt in range(self._CONNECT_ATTEMPTS):
            try:
                sio.connect(self._url, headers=self._socket_headers(), transports=["websocket"])
                return
            except socketio.exceptions.ConnectionError as e:
                if attempt == self._CONNECT_ATTEMPTS - 1:
                    raise click.ClickException(
                        f"Could not open a Socket.io connection to {self._url} after "
                        f"{self._CONNECT_ATTEMPTS} attempts ({e}). Foundry may be busy; "
                        "it is safe to retry.") from None
                delay = self._BACKOFF_BASE * 2 ** attempt
                time.sleep(delay + random.uniform(0, delay / 2))

    def _discover_user_id(self) -> str:
        result: list = [None]
        done = threading.Event()
        sio = socketio.Client(logger=False, engineio_logger=False)

        @sio.event
        def connect():
            def on_data(data):
                result[0] = data
                done.set()
            sio.emit("getJoinData", callback=on_data)

        self._socket_connect(sio)
        done.wait(timeout=10)
        sio.disconnect()

        data = result[0]
        if not data:
            raise click.ClickException(
                "Foundry did not send its join data within 10s. Nothing was written; "
                "it is safe to retry.")

        users = data.get("users", [])
        for u in users:
            if u.get("name", "").lower() == self._gm_user.lower():
                return u["_id"]

        names = [u.get("name") for u in users]
        raise click.ClickException(f"User '{self._gm_user}' not found. Available: {names}")

    def connect(self):
        self._check_world()
        self._request("GET", "/join")
        user_id = self.user_id = self._discover_user_id()
        # v14 rejects the join POST without a same-origin fetch header, and
        # expects username + userId in place of the old lowercase userid.
        r = self._request("POST", "/join",
                          headers={"Sec-Fetch-Site": "same-origin"},
                          json={"action": "join", "username": self._gm_user,
                                "userId": user_id,
                                "password": self._gm_password})
        r.raise_for_status()
        self._socket_connect(self._sio)
        if not self._ready.wait(timeout=10):
            raise click.ClickException("Socket.io connection timed out")
        self._connected = True

    def disconnect(self):
        if self._connected:
            self._sio.disconnect()
            self._connected = False

    def fetch(self, path: str) -> bytes | None:
        """A file from Foundry's Data directory, by its Data-relative path, as
        documents refer to it; None if the server has no such file."""
        r = self._request("GET", "/" + quote(path.lstrip("/")))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content

    def send(self, payload: dict) -> dict:
        """One modifyDocument request, as is; connects on first use."""
        action = payload.get("action")
        return self._emit("modifyDocument", payload, timeout_message=(
            f"Foundry did not answer {action} {payload.get('type')} within 15s. " + (
                "Nothing was written; it is safe to retry." if action == "get" else
                "The write may or may not have been applied; read the document "
                "before retrying.")))

    def browse(self, pattern: str) -> list[str]:
        """Data-relative paths of the files matching a wildcard pattern such as
        assets/tokens/goblin_*.png, the way Foundry resolves random token images."""
        r = self._emit("manageFiles",
                       {"action": "browseFiles", "storage": "data", "target": pattern},
                       {"wildcard": True},
                       timeout_message=f"Foundry did not list files for '{pattern}' within 15s. "
                                       "Nothing was written; it is safe to retry.")
        return r.get("files", [])

    def _emit(self, event: str, *args, timeout_message: str) -> dict:
        if not self._connected:
            self.connect()
        result: list = [None]
        done = threading.Event()

        def ack(response):
            result[0] = response
            done.set()

        self._sio.emit(event, args if len(args) > 1 else args[0], callback=ack)
        if not done.wait(timeout=15):
            raise click.ClickException(timeout_message)
        r = result[0]
        if r.get("error"):
            error = r["error"]
            raise click.ClickException(error.get("message", str(error))
                                       if isinstance(error, dict) else str(error))
        return r
