"""Schema-enforcing stub of the OpenCode 2.6.5 HTTP API subset used by ask_router.py.

Request bodies and query parameters are validated against the pinned OpenAPI document
(tests/contract/opencode-2.6.5-openapi.json, fetched from a live 2.6.5 server); session
responses are validated too. A contract violation is answered with HTTP 599 and recorded
in ``violations`` so the test fails loudly. Basic auth is required.
"""
from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import jsonschema

OPENAPI = json.loads((Path(__file__).parent / "contract" / "opencode-2.6.5-openapi.json").read_text())
ROUTES = [("get", "/api/session"), ("post", "/api/session"), ("delete", "/api/session/{sessionID}"),
          ("post", "/api/session/{sessionID}/prompt"), ("get", "/api/skill")]


def _with_components(schema: dict) -> dict:
    return {**schema, "components": OPENAPI["components"]}


def validate(value, schema) -> None:
    jsonschema.validate(value, _with_components(schema), cls=jsonschema.Draft202012Validator)


def match(method: str, path: str):
    parts = path.rstrip("/").split("/")
    for m, template in ROUTES:
        t = template.split("/")
        if m != method or len(t) != len(parts):
            continue
        params = {}
        for a, b in zip(t, parts):
            if a.startswith("{"):
                params[a[1:-1]] = b
            elif a != b:
                break
        else:
            return template, params
    return None


class StubOpenCode:
    def __init__(self, password: str = "stub-secret"):
        self.password = password
        self.sessions: dict[str, dict] = {}
        self.items: dict[str, dict] = {}        # message id -> {session, body}
        self.requests: list[tuple[str, str, dict, object]] = []
        self.violations: list[str] = []
        self.fail_prompts = 0                   # answer this many prompts with 502 first

    def add_session(self, sid: str, directory: str, updated: float, archived: bool = False,
                    title: str = "work") -> None:
        t = {"created": updated - 1000, "updated": updated}
        if archived:
            t["archived"] = updated
        self.sessions[sid] = {"id": sid, "projectID": "prj_stub", "cost": 0,
                              "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                              "time": t, "title": title, "location": {"directory": directory}}

    def start(self) -> "StubOpenCode":
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self): stub._handle(self, "get")
            def do_POST(self): stub._handle(self, "post")
            def do_DELETE(self): stub._handle(self, "delete")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _send(self, h, status: int, body=None) -> None:
        data = b"" if body is None else json.dumps(body).encode()
        h.send_response(status)
        if data:
            h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _violation(self, h, msg: str) -> None:
        self.violations.append(msg)
        self._send(h, 599, {"_tag": "ContractViolation", "message": msg})

    def _handle(self, h, method: str) -> None:
        expected = "Basic " + base64.b64encode(f"opencode:{self.password}".encode()).decode()
        if h.headers.get("Authorization") != expected:
            return self._send(h, 401, {"_tag": "Unauthorized", "message": "auth"})
        url = urlsplit(h.path)
        found = match(method, url.path)
        if not found:
            return self._violation(h, f"route not in the 2.6.5 subset: {method} {url.path}")
        template, params = found
        op = OPENAPI["paths"][template][method]
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        declared = {p["name"]: p for p in op.get("parameters", []) if p["in"] == "query"}
        for k, v in query.items():
            name = k.split("[")[0]
            if name not in declared:
                return self._violation(h, f"undeclared query parameter {k}")
            if name == k:
                try:
                    validate(v, declared[name]["schema"])
                except jsonschema.ValidationError as exc:
                    return self._violation(h, f"query {k}: {exc.message}")
        body = None
        size = int(h.headers.get("Content-Length") or 0)
        if size:
            body = json.loads(h.rfile.read(size))
        schema = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
        if schema:
            try:
                validate(body, schema)
            except jsonschema.ValidationError as exc:
                return self._violation(h, f"{method} {template} body: {exc.message}")
        self.requests.append((method, template, query, body))
        return self._dispatch(h, method, template, params, query, body, op)

    def _ok(self, h, op, value, wrap=True) -> None:
        body = {"data": value} if wrap else value
        schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        try:
            validate(body, schema)
        except jsonschema.ValidationError as exc:
            return self._violation(h, f"stub response off-contract: {exc.message}")
        self._send(h, 200, body)

    def _dispatch(self, h, method, template, p, q, body, op) -> None:
        if (method, template) == ("get", "/api/session"):
            rows = [s for s in self.sessions.values()
                    if ("directory" not in q or s["location"]["directory"] == q["directory"])
                    and (q.get("archived") != "false" or "archived" not in s["time"])]
            rows.sort(key=lambda s: s["time"]["updated"], reverse=q.get("order") == "desc")
            return self._ok(h, op, {"data": rows, "cursor": {"previous": None, "next": None}}, wrap=False)
        if (method, template) == ("post", "/api/session"):
            sid = body["id"]
            if sid not in self.sessions:
                self.add_session(sid, body["location"]["directory"], time.time() * 1000, title=body.get("title"))
            return self._ok(h, op, self.sessions[sid])
        sid = p["sessionID"]
        if sid not in self.sessions:
            return self._send(h, 404, {"_tag": "NotFound", "message": "session"})
        if method == "delete":
            del self.sessions[sid]
            return self._send(h, 204)
        if self.fail_prompts:
            self.fail_prompts -= 1
            return self._send(h, 502, {"_tag": "Upstream", "message": "try again"})
        mid = body.get("id")
        if mid in self.items and self.items[mid]["session"] != sid:
            return self._send(h, 409, {"_tag": "Conflict", "message": "id used in another session"})
        self.items.setdefault(mid, {"session": sid, "body": body})
        # Session.Inbox.User is a large union; ask_router reads nothing from it.
        self._send(h, 200, {"data": {"id": mid, "type": "user", "delivery": body.get("delivery")}})
