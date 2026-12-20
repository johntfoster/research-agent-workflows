#!/usr/bin/env python3
"""Deliver live-preview questions into the project's live OpenCode session.

The live preview (watch.py) records each "Ask" in
.agent-runtime/preview/questions.jsonl and calls deliver_pending() server-side,
so the browser never sees OpenCode's address or password. Each question goes,
as a queued message, to one OpenCode session:

  target   the most recently active, non-archived root session whose location
           is this checkout (the preview's repository root or worktree);
  else     a new session titled "[preview] <repo>: questions" at that location.

Delivery is idempotent: the message ID is derived from the checkout and the
question ID, and the chosen session is recorded on the question, so a retry
after a timeout never adds a second copy (OpenCode returns the original item).
Questions that could not be delivered stay "new" with the error and are retried
on the next Ask or by running this script.

Server discovery (tools/opencode_api.py): OPENCODE_SERVER_URL plus
OPENCODE_SERVER_USERNAME/OPENCODE_SERVER_PASSWORD from the environment, else the
local OpenCode background service. The same code runs on a workstation and in a
Codespace where `opencode` or `opencode serve` is running.

    python3 .agent/shared/tools/preprint_site/ask_router.py            # deliver queued questions
    python3 .agent/shared/tools/preprint_site/ask_router.py --status   # server and target session
    python3 .agent/shared/tools/preprint_site/ask_router.py --dry-run  # show what would be sent

Standard library only.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import opencode_api  # noqa: E402

HEADER = ("PREVIEW QUESTION - asked from the manuscript's live HTML preview (select text -> Ask). "
          "Answer it; it names the TeX source of the passage.")


def root_dir() -> Path:
    return Path(os.environ.get("PREPRINT_SITE_ROOT") or Path.cwd()).resolve()


def inbox(root: Path) -> Path:
    return root / ".agent-runtime" / "preview" / "questions.jsonl"


def repo_name(root: Path) -> str:
    """research-project.yml's id (the same in every worktree), else the directory name."""
    try:
        return str(json.loads((root / "research-project.yml").read_text())["id"])
    except (OSError, ValueError, KeyError, TypeError):
        return root.name


def session_title(root: Path) -> str:
    return f"[preview] {repo_name(root)}: questions"


def message_text(q: dict) -> str:
    return f"{HEADER}\n\n[preview question {q['id']}, asked {q['time']}]\n{q['prompt'].rstrip()}\n"


def message_id(root: Path, q: dict) -> str:
    return opencode_api.derive_id("msg_ask", "message", str(root), q["id"])


def last_active(s: dict) -> float:
    t = s.get("time") or {}
    return max(float(t.get(k) or 0) for k in ("updated", "viewed", "busy", "idle", "created"))


def target_session(client: opencode_api.Client, root: Path) -> dict | None:
    candidates = [s for s in client.sessions(str(root))
                  if not (s.get("time") or {}).get("archived") and not s.get("parentID")
                  and (s.get("location") or {}).get("directory") == str(root)]
    return max(candidates, key=last_active) if candidates else None


def deliver(client: opencode_api.Client, root: Path, q: dict) -> dict:
    """Queue one question in the target session. Returns {session, message, created}."""
    sid, created = q.get("session"), False
    if not sid:
        target = target_session(client, root)
        if target:
            sid = target["id"]
        else:
            sid = opencode_api.derive_id("ses_ask", "session", str(root), q["id"])
            client.create_session(sid, session_title(root), str(root))
            created = True
        q["session"] = sid              # a retry goes to the same session (message IDs are per session)
    mid = message_id(root, q)
    client.prompt(sid, mid, message_text(q), delivery="queue",
                  metadata={"source": "preprint-preview", "question": q["id"]})
    return {"session": sid, "message": mid, "created": created}


def deliver_pending(root: Path | None = None, client: opencode_api.Client | None = None,
                    only: str | None = None) -> list[dict]:
    """Deliver every queued question (or just `only`). Returns one result per attempt."""
    root = (root or root_dir()).resolve()
    path = inbox(root)
    if not path.exists():
        return []
    results: list[dict] = []
    with path.open("r+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rows = [json.loads(line) for line in fh if line.strip()]
        pending = [r for r in rows if r.get("status") == "new" and (only is None or r["id"] == only)]
        if pending:
            try:
                client = client or opencode_api.Client()
            except opencode_api.OpenCodeError as exc:
                client = None
                for r in pending:
                    r["error"] = str(exc)
                    results.append({"id": r["id"], "delivered": False, "error": str(exc)})
            if client is not None:
                for r in pending:
                    try:
                        res = deliver(client, root, r)
                    except opencode_api.OpenCodeError as exc:
                        r["error"] = str(exc)
                        results.append({"id": r["id"], "delivered": False, "error": str(exc)})
                        continue
                    r.update(status="delivered", session=res["session"], message=res["message"],
                             delivered=time.strftime("%Y-%m-%dT%H:%M:%S"))
                    r.pop("error", None)
                    results.append({"id": r["id"], "delivered": True, **res})
            fh.seek(0)
            fh.truncate()
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show the server and the target session")
    mode.add_argument("--dry-run", action="store_true", help="print queued messages without sending")
    args = ap.parse_args()
    root = root_dir()
    if args.dry_run:
        path = inbox(root)
        rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []
        for r in (r for r in rows if r.get("status") == "new"):
            print(f"--- {message_id(root, r)}\n{message_text(r)}")
        return 0
    if args.status:
        try:
            client = opencode_api.Client()
            target = target_session(client, root)
        except opencode_api.OpenCodeError as exc:
            print(f"OpenCode: unavailable ({exc})")
            return 1
        print(f"OpenCode: {client.base_url}")
        print(f"location: {root}")
        print("target session: " + (f"{target['id']} ({target.get('title', '')})" if target
                                    else f"none; the next question creates \"{session_title(root)}\""))
        return 0
    results = deliver_pending(root)
    for r in results:
        print(json.dumps(r))
    if not results:
        print("no queued questions")
    return 0 if all(r["delivered"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
