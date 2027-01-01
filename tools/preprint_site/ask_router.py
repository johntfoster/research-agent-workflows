#!/usr/bin/env python3
"""Deliver live-preview questions into the project's live OpenCode or OpenClaw session.

The live preview (watch.py) records each "Ask" in
.agent-runtime/preview/questions.jsonl and calls deliver_pending() server-side,
so the browser never sees a server address or password. PREVIEW_QUESTION_TARGET, in
the preview server's environment, is opencode (default) or openclaw. It is recorded on
each question when it is asked, and only that one target ever receives the question.

With OpenCode, each question goes, as a queued message, to one session:

  target   the most recently active, non-archived root session whose location
           is this checkout (the preview's repository root or worktree);
  else     a new session titled "[preview] <repo>: questions" at that location.

Delivery is idempotent: the message ID is derived from the checkout and the
question ID, and the chosen session is recorded on the question, so a retry
after a timeout never adds a second copy (OpenCode returns the original item).
Questions that could not be delivered stay "new" with the error and are retried
on the next Ask or by running this script.

With OpenClaw (tools/openclaw_api.py lists its settings), each new question goes to a chat
of the configured agent whose workspace is exactly this checkout: the one the Ask box
showed; without it, the one open in a dashboard window now; with none open, the one a
person used last. Subagents, automation runs, archived sessions and other checkouts never
count, even when open. With no such chat the question stays queued with the reason.
`start_preview.py --follow` selects this, and `--session KEY` pins one chat instead; both
work at any time through route.json next to the inbox. The chat is stored on the question
before sending, so a retry after a timeout repeats the same message ID there and the
Gateway does not run it twice.

OpenCode server discovery (tools/opencode_api.py): OPENCODE_SERVER_URL plus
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
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import openclaw_api  # noqa: E402
import opencode_api  # noqa: E402

TARGETS = {"opencode": "OpenCode", "openclaw": "OpenClaw"}

HEADER = ("PREVIEW QUESTION - asked from the manuscript's live HTML preview (select text -> Ask). "
          "Answer it; it names the TeX source of the passage.")


def target_from_environment(env=os.environ) -> str:
    """Where new questions go: opencode (the default) or openclaw."""
    target = env.get("PREVIEW_QUESTION_TARGET", "").strip().lower() or "opencode"
    if target not in TARGETS:
        raise ValueError(f"PREVIEW_QUESTION_TARGET must be opencode or openclaw, not {target!r}")
    return target


def route_file(root: Path) -> Path:
    return inbox(root).with_name("route.json")


def route(root: Path) -> dict:
    """What start_preview.py stored: "session" (pinned key), "follow" (true) and "origin" (of a portal)."""
    try:
        value = json.loads(route_file(root).read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{route_file(root)} is damaged; run start_preview.py --session again")
    return value


def current_target(root: Path) -> str:
    """Where a question asked now goes: --session and --follow select OpenClaw, else the setting decides."""
    r = route(root)
    return "openclaw" if r.get("session") or r.get("follow") else target_from_environment()


def openclaw_client(root: Path) -> openclaw_api.Client:
    client = openclaw_api.Client()
    r = route(root)
    client.session_key = r.get("session") or ("" if r.get("follow") else client.session_key)
    return client


def describe_target(root: Path) -> dict:
    """The app and chat the next question goes to, or why it would stay queued."""
    app = ""
    try:
        app = current_target(root)
        if app == "openclaw":
            s = openclaw_api.choose(openclaw_client(root), root)
            return {"app": TARGETS[app], "session": s["key"], "title": openclaw_api.title(s)}
        s = target_session(opencode_api.Client(), root)
        return {"app": TARGETS[app], "session": s["id"] if s else "",
                "title": (s.get("title") or "untitled session") if s else "a new session"}
    except (opencode_api.OpenCodeError, openclaw_api.OpenClawError, ValueError) as exc:
        return {"app": TARGETS.get(app, ""), "error": str(exc)}


def question_target(q: dict) -> str:
    """The target recorded when the question was asked (none: asked before there was a choice)."""
    return q.get("target") or "opencode"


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
    if question_target(q) == "openclaw":
        return "preprint-preview-" + hashlib.sha256(f"{root}\0{q['id']}".encode()).hexdigest()[:40]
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


def openclaw_text(q: dict) -> str:
    """The message with commands and skill references in the passage or question made inert."""
    text = message_text(q)
    checkout = (q.get("openclaw") or {}).get("checkout")
    if checkout:
        text = text.rstrip("\n") + ("\n\nThis preview shows another checkout of the repository than this chat's "
                                   f"workspace. The files named above are in `{checkout}`; read and edit them there.\n")
    return openclaw_api.plain_text(text)


def deliver_openclaw(client: openclaw_api.Client, root: Path, q: dict, save) -> dict:
    """Queue one question in this checkout's OpenClaw chat. Returns {session, title, message, created, moved}."""
    mid = message_id(root, q)
    pinned = q.get("openclaw")          # an earlier attempt whose outcome is unknown
    if not pinned:
        s = openclaw_api.choose(client, root, q.get("shown") or "")
        q["openclaw"] = {"key": s["key"], "sessionId": s["sessionId"], "title": openclaw_api.title(s)}
        if Path(s["workspaceDir"]).resolve() != root:
            q["openclaw"]["checkout"] = str(root)       # the chat must be told where the files are
        save()                          # before sending: a crash must not lose where it went
    to = q["openclaw"]
    try:
        client.send(to["key"], to["sessionId"], openclaw_text(q), mid)
    except openclaw_api.OpenClawError as exc:
        if exc.refused and not pinned:
            del q["openclaw"]           # certainly not accepted: the next attempt may choose again
        elif exc.reason == "chat-input-failed":
            raise openclaw_api.OpenClawError(f"{exc}. OpenClaw will not run this copy; ask the question again") from None
        elif exc.reason in openclaw_api.NOT_RECORDED:
            raise openclaw_api.OpenClawError(f"{exc} An earlier attempt may have arrived in {to['key']}; "
                                             "check there, and ask again if it did not") from None
        raise
    return {"session": to["key"], "title": to.get("title") or to["key"], "message": mid, "created": False,
            "moved": bool(q.get("shown")) and q["shown"] != to["key"]}      # not the chat the box showed


def deliver_pending(root: Path | None = None, client: opencode_api.Client | None = None,
                    only: str | None = None) -> list[dict]:
    """Deliver every queued question (or just `only`). Returns one result per attempt."""
    root = (root or root_dir()).resolve()
    path = inbox(root)
    if not path.exists():
        return []
    results: list[dict] = []
    errors = (opencode_api.OpenCodeError, openclaw_api.OpenClawError)
    clients: dict = {"opencode": client} if client else {}
    with path.open("r+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rows = [json.loads(line) for line in fh if line.strip()]

        def save() -> None:
            fh.seek(0)
            fh.truncate()
            fh.writelines(json.dumps(r) + "\n" for r in rows)
            fh.flush()

        for r in rows:
            if r.get("status") != "new" or (only is not None and r["id"] != only):
                continue
            target = question_target(r)
            try:
                if target not in TARGETS:
                    raise openclaw_api.OpenClawError(f"unknown question target {target!r}")
                if target not in clients:
                    try:
                        clients[target] = openclaw_client(root) if target == "openclaw" else opencode_api.Client()
                    except errors as exc:
                        clients[target] = exc       # the same answer for every question
                if isinstance(clients[target], Exception):
                    raise clients[target]
                if target == "openclaw":
                    res = deliver_openclaw(clients[target], root, r, save)
                else:
                    res = deliver(clients[target], root, r)
            except errors as exc:
                r["error"] = str(exc)
                results.append({"id": r["id"], "delivered": False, "error": str(exc)})
                continue
            r.update(status="delivered", session=res["session"], message=res["message"],
                     delivered=time.strftime("%Y-%m-%dT%H:%M:%S"))
            r.pop("error", None)
            results.append({"id": r["id"], "delivered": True, **res})
        if results:
            save()
    return results


def status_opencode(root: Path) -> int:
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


def status_openclaw(root: Path) -> int:
    try:
        s = openclaw_api.choose(openclaw_client(root), root)
    except openclaw_api.OpenClawError as exc:
        print(f"OpenClaw: no target ({exc})")
        return 1
    print(f"OpenClaw, {'pinned' if openclaw_client(root).session_key else 'following the open or last used chat'}\n"
          f"location: {root}\ntarget session: {s['key']} ({openclaw_api.title(s)})")
    return 0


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
            target = current_target(root)
        except ValueError as exc:
            print(exc)
            return 2
        return status_openclaw(root) if target == "openclaw" else status_opencode(root)
    results = deliver_pending(root)
    for r in results:
        print(json.dumps(r))
    if not results:
        print("no queued questions")
    return 0 if all(r["delivered"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
