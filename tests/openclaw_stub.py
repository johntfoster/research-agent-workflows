#!/usr/bin/env python3
"""Stand-in `openclaw` CLI: `gateway call sessions.list|system-presence|chat.send --params JSON --json`.

Follows OpenClaw 2026.12.25: closed parameter objects, JSON errors with exit 1, and one
run per idempotencyKey. State is $OPENCLAW_STUB/state.json; `mode` there sets a failure.
Any other method or flag (--admin above all) fails the call."""
import json
import os
from pathlib import Path
import sys
import time

SEND = {"sessionKey", "sessionId", "expectedSessionId", "message", "idempotencyKey", "queueMode"}
# Valid in chat.send, but refused without operator.admin, with the Gateway's own wording.
ADMIN = {"suppressCommandInterpretation": "system provenance", "systemInputProvenance": "system provenance",
         "systemProvenanceReceipt": "system provenance", "originatingChannel": "originating route",
         "originatingTo": "originating route", "originatingAccountId": "originating route",
         "originatingThreadId": "originating route"}
LIST = {"agentId", "archived", "limit", "offset"}


def fail(code, message, retryable=False, reason=None, kind="gateway_request_error"):
    err = {"type": kind, "code": code, "message": message, "retryable": retryable}
    if reason:
        err["details"] = {"reason": reason}
    print(json.dumps({"ok": False, "error": err}))
    sys.exit(1)


def main():
    path = Path(os.environ["OPENCLAW_STUB"]) / "state.json"
    state = json.loads(path.read_text())

    def save():         # whole files only: presence is read while sessions.list runs
        tmp = path.with_suffix(f".{os.getpid()}")
        tmp.write_text(json.dumps(state))
        tmp.replace(path)

    argv = sys.argv[1:]
    if (len(argv) != 8 or argv[:2] != ["gateway", "call"] or argv[3] != "--params"
            or argv[5:7] != ["--json", "--timeout"]):
        print("SECRET-TOKEN unexpected arguments", file=sys.stderr)
        sys.exit(2)
    method, p, mode = argv[2], json.loads(argv[4]), state.get("mode")
    if method == "system-presence" and p == {}:       # not in `calls`: it runs beside sessions.list
        if state.get("presence") == "down":
            fail("UNAVAILABLE", "presence is not available", True)
        print(json.dumps(state.get("presence", [])))
        return
    state["calls"].append([method, p])
    save()
    if mode == "down":
        fail(None, "Gateway not reachable at ws://user:SECRET-TOKEN@127.0.0.1:1/?token=SECRET-TOKEN (ECONNREFUSED).",
             kind="gateway_transport_error")
    if mode == "garbage":
        print("SECRET-TOKEN")
        sys.exit(1)
    if method == "sessions.list" and set(p) <= LIST:
        rows = [s for s in state["sessions"] if s["agentId"] == p["agentId"]]
        part = rows[p["offset"]:p["offset"] + min(p["limit"], state.get("page", 1000))]
        more = p["offset"] + len(part) < len(rows)
        print(json.dumps({"sessions": part, "hasMore": more}))
    elif method == "chat.send" and set(p) - set(ADMIN) == SEND:
        for field in ADMIN:
            if p.get(field) or mode == "refuse-admin":
                fail("INVALID_REQUEST", f"{ADMIN[field]} fields require admin scope")
        row = next((s for s in state["sessions"] if s["key"] == p["sessionKey"]), None)
        if not row or row["sessionId"] != p["expectedSessionId"]:
            fail("INVALID_REQUEST", "The destination session changed.", reason="session-incarnation-changed")
        if mode == "busy":
            fail("UNAVAILABLE", "Gateway is restarting", True)
        if mode == "input-failed":
            fail("UNAVAILABLE", "chat input failed", reason="chat-input-failed")
        known = state["runs"].get(p["idempotencyKey"])
        if known and known != p:
            fail("INVALID_REQUEST", "This message ID was already used", reason="chat-request-conflict")
        state["runs"][p["idempotencyKey"]] = p
        save()
        if mode == "accept-then-hang":
            time.sleep(30)
        print(json.dumps({"runId": p["idempotencyKey"], "status": "in_flight" if known else "started"}))
    else:
        fail("INVALID_REQUEST", f"invalid {method} params")


if __name__ == "__main__":
    main()
