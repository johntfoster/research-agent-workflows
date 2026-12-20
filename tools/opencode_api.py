#!/usr/bin/env python3
"""Minimal standard-library client for an OpenCode 2.x server's HTTP API.

Server discovery, in order:

1. ``OPENCODE_SERVER_URL`` with ``OPENCODE_SERVER_USERNAME`` (default ``opencode``) and
   ``OPENCODE_SERVER_PASSWORD`` from the environment. This is how a Codespace (or any
   machine) running ``opencode serve`` with ``OPENCODE_SERVER_PASSWORD`` set is reached.
2. The local server: the single loopback port owned by this user on which an ``opencode``
   process listens, with ``OPENCODE_SERVER_PASSWORD`` if set (``opencode serve``), else the
   background service's password from ``~/.config/opencode/service.json`` (or
   ``OPENCODE_SERVICE_FILE``).

The password is read at call time and only ever sent in the Authorization header; it is
never printed, logged, returned or written anywhere. Responses are unwrapped from
OpenCode's ``{"data": ...}`` envelope. Request shapes follow the pinned 2.6.5
``/openapi.json`` (tests/contract/opencode-2.6.5-openapi.json).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class OpenCodeError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def derive_id(prefix: str, *parts: str) -> str:
    """Stable OpenCode ID (``ses...`` / ``msg_...``) from a key: retries are idempotent."""
    return prefix + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def _loopback_port() -> int:
    out = subprocess.run(["ss", "-Hltnp"], capture_output=True, text=True, check=False).stdout
    found = set()
    for line in out.splitlines():
        m = re.search(r"(?:127\.0\.0\.1|\[::1\]):(\d+)\s.*\"opencode\",pid=(\d+)", line)
        if not m:
            continue
        try:
            if Path(f"/proc/{m[2]}").stat().st_uid == os.getuid():
                found.add(int(m[1]))
        except OSError:
            continue
    if len(found) != 1:
        raise OpenCodeError(f"found {len(found)} OpenCode servers on loopback owned by this user; "
                            "set OPENCODE_SERVER_URL (and OPENCODE_SERVER_PASSWORD)")
    return found.pop()


def discover() -> tuple[str, str, str]:
    """(base URL, username, password) of the OpenCode server for this machine."""
    user = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode")
    url = os.environ.get("OPENCODE_SERVER_URL", "").strip().rstrip("/")
    password = os.environ.get("OPENCODE_SERVER_PASSWORD")
    if url:
        return url, user, password or ""
    if password is None:
        service = Path(os.environ.get("OPENCODE_SERVICE_FILE") or "~/.config/opencode/service.json").expanduser()
        try:
            password = str(json.loads(service.read_text())["password"])
        except (OSError, ValueError, KeyError):
            raise OpenCodeError("no OPENCODE_SERVER_URL, no OPENCODE_SERVER_PASSWORD and no readable "
                                "OpenCode service credentials; start OpenCode (run `opencode`) or set "
                                "OPENCODE_SERVER_URL") from None
    return f"http://127.0.0.1:{_loopback_port()}", user, password


class Client:
    def __init__(self, base_url: str | None = None, username: str = "opencode",
                 password: str | None = None, timeout: float = 20.0):
        if base_url is None:
            base_url, username, password = discover()
        self.base_url = base_url.rstrip("/")
        self._auth = ("Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
                      if password else None)
        self.timeout = timeout
        # Never send loopback (or explicit) server calls through a proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __repr__(self) -> str:  # never show credentials
        return f"Client({self.base_url!r})"

    def request(self, method: str, path: str, params: dict[str, str] | None = None,
                body: Any = None) -> Any:
        url = self.base_url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Accept": "application/json"}
        if self._auth:
            headers["Authorization"] = self._auth
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                err = json.loads(exc.read() or b"{}")
                detail = err.get("message") or err.get("_tag") or ""
            except ValueError:
                pass
            raise OpenCodeError(f"OpenCode {method} {path}: HTTP {exc.code} {detail}".strip(),
                                exc.code) from None
        except (urllib.error.URLError, OSError) as exc:
            raise OpenCodeError(f"OpenCode server unreachable at {self.base_url}: {exc}") from None
        if not raw:
            return None
        value = json.loads(raw)
        if isinstance(value, dict) and set(value) >= {"data"} and len(value) <= 2:
            return value["data"]
        return value

    # --- calls used by the shared tools --------------------------------------------------
    def sessions(self, directory: str) -> list[dict]:
        return self.request("GET", "/api/session", {"directory": directory, "archived": "false",
                                                    "parentID": "null", "order": "desc"}) or []

    def create_session(self, session_id: str, title: str, directory: str) -> dict:
        return self.request("POST", "/api/session", body={"id": session_id, "title": title,
                                                           "location": {"directory": directory}})

    def prompt(self, session_id: str, message_id: str, text: str, delivery: str = "queue",
               metadata: dict | None = None) -> dict:
        body: dict[str, Any] = {"id": message_id, "text": text, "delivery": delivery}
        if metadata:
            body["metadata"] = metadata
        return self.request("POST", f"/api/session/{session_id}/prompt", body=body)

    def delete_session(self, session_id: str) -> None:
        self.request("DELETE", f"/api/session/{session_id}")

    def skills(self, directory: str, tries: int = 6) -> list[dict]:
        """Skills registered for a location (the first query may return an empty snapshot)."""
        data: list[dict] = []
        for attempt in range(tries):
            data = self.request("GET", "/api/skill", {"location[directory]": directory}) or []
            if data:
                break
            time.sleep(0.5 * (attempt + 1))
        return data
