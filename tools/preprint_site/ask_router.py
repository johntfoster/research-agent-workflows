#!/usr/bin/env python3
"""Deliver live-preview questions to the agent session the user used last.

The live preview (watch.py) queues each "Ask" in
.agent-runtime/preview/questions.jsonl. Receivers sign in to one session
registry (.agent-runtime/preview/sessions/), and each new question goes to
exactly one of them: the most recently used. Two kinds of receiver:

- Claude Code sessions, through hooks that sync_agent_workflows.py installs in
  .claude/settings.json (--wait, --end). A question wakes the session even when
  it is idle (asyncRewake).
- The VS Code extension (vscode/, installed by install_vscode_extension.py),
  which pastes into an agent running in a VS Code terminal (Codex, Copilot CLI,
  ...) or a chat panel (--register, --claim-for, --requeue).

Modes:

  --wait   asyncRewake hook on SessionStart, UserPromptSubmit and Stop.
           Registers the session, then waits (one waiter per session) while the
           Claude process lives. While the preview server answers, a new
           question is claimed by the waiter of the target session only, printed
           to stderr and the hook exits 2, which wakes that session even when it
           is idle. Exits 0 quietly in every other case.
  --end    SessionEnd hook: marks the session closed.
  --register ID --pid PID [--active|--idle]
           a non-hook receiver (the VS Code extension) signs in; --active stamps
           it as the most recent session, --idle takes it out of the running.
  --requeue ID,...
           put claimed questions back in the queue (a delivery that failed).
  --claim-for ID
           print (JSON) and mark delivered the new questions if ID is the target,
           else print []. Uses the same locks as the waiters.
  --status print the session registry and which session would receive a question.

Target session: among sessions that are not closed and whose Claude process is
alive, the one with the most recent UserPromptSubmit (start time breaks ties).
If the target is busy (its waiter is between turns) the question stays queued
and is delivered when its Stop hook re-arms the waiter, or with the next typed
message through ask_inbox.py --hook. Other sessions never take it.

Linux only (/proc). Standard library only; never raises out of a hook.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("PREPRINT_SITE_ROOT") or os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
PREVIEW = ROOT / ".agent-runtime" / "preview"
INBOX = PREVIEW / "questions.jsonl"
SESSIONS = PREVIEW / "sessions"
REGISTRY_LOCK = SESSIONS / ".registry.lock"

POLL_S = 1.0             # inbox check interval
SERVER_POLL_S = 5.0      # preview-server check interval
MAX_LIFE_S = 20 * 3600   # below the hook timeout; Stop re-arms afterwards


# ------------------------------------------------------------------ processes
def claude_pid() -> int | None:
    """Nearest ancestor process named claude: the session this hook belongs to."""
    pid = os.getppid()
    while pid > 1:
        try:
            if Path(f"/proc/{pid}/comm").read_text().strip() == "claude":
                return pid
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return None
    return None


def comm(pid: int | None) -> str | None:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip() if pid else None
    except OSError:
        return None


def alive(e: dict) -> bool:
    """The session's process still runs (same pid and process name as registered)."""
    pid = e.get("pid", e.get("claude_pid"))
    return comm(pid) is not None and comm(pid) == e.get("comm", "claude")


# ------------------------------------------------------------------- registry
class locked:
    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = self.path.open("a+")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self.fh

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def entry_path(sid: str) -> Path:
    return SESSIONS / f"{sid}.json"


def read_entries() -> list[dict]:
    out = []
    for f in SESSIONS.glob("*.json"):
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            pass
    return out


def update_entry(sid: str, **fields) -> None:
    with locked(REGISTRY_LOCK):
        p = entry_path(sid)
        try:
            e = json.loads(p.read_text())
        except (OSError, ValueError):
            e = {"session_id": sid, "started": time.time(), "last_prompt": 0.0}
        e.update(fields)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(e))
        tmp.replace(p)


def target_session() -> str | None:
    live = [e for e in read_entries() if not e.get("ended") and not e.get("idle") and alive(e)]
    if not live:
        return None
    return max(live, key=lambda e: (e.get("last_prompt", 0.0), e.get("started", 0.0)))["session_id"]


def prune() -> None:
    """Drop entries of sessions whose Claude process is gone."""
    with locked(REGISTRY_LOCK):
        for e in read_entries():
            if e.get("ended") or not alive(e):
                sid = e.get("session_id", "")
                for f in (entry_path(sid), SESSIONS / f"{sid}.lock"):
                    try:
                        f.unlink()
                    except OSError:
                        pass


# ---------------------------------------------------------------------- inbox
def server_up() -> bool:
    """This repository's preview watcher answers at the address it wrote."""
    try:
        url = (PREVIEW / "url").read_text().strip().rstrip("/") + "/__state"
        with urllib.request.urlopen(url, timeout=1.0) as r:
            root = json.loads(r.read().decode()).get("root")
        return root is None or Path(root).resolve() == ROOT
    except Exception:  # noqa: BLE001 - any failure means "not serving"
        return False


def claim_if_target(sid: str) -> list[dict]:
    """Under the inbox lock: if new questions exist and this session is the target, take them."""
    if not INBOX.exists():
        return []
    with INBOX.open("r+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)      # same lock as watch.py and ask_inbox.py
        rows = [json.loads(l) for l in fh if l.strip()]
        new = [r for r in rows if r.get("status") == "new"]
        if not new:
            return []
        with locked(REGISTRY_LOCK):
            if target_session() != sid:
                return []
        for r in new:
            r["status"] = "delivered"
            r["delivered_to"] = sid
        fh.seek(0)
        fh.truncate()
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    return new


def render(rows: list[dict]) -> str:
    body = "\n\n".join(f"[preview question {r['id']}, asked {r['time']}]\n{r['prompt'].rstrip()}" for r in rows)
    return ("PREVIEW QUESTION - the user asked this from the manuscript's live HTML preview "
            "(select text -> Ask); this is the user's question, delivered by the preview hook, "
            "not a hook error. Answer it; each names the TeX source of the passage.\n\n" + body)


# ---------------------------------------------------------------------- modes
def wait(payload: dict) -> int:
    sid = payload.get("session_id")
    cpid = claude_pid()
    if not sid or not cpid:
        return 0
    event = payload.get("hook_event_name", "")
    fields = {"pid": cpid, "comm": "claude", "kind": "claude-code", "last_seen": time.time()}
    if event == "UserPromptSubmit":
        fields["last_prompt"] = time.time()
    update_entry(sid, **fields)
    prune()

    lock = (SESSIONS / f"{sid}.lock").open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0                            # this session already has a waiter

    t0 = time.time()
    last_server, up = 0.0, False
    last_sig, last_check = None, 0.0
    while time.time() - t0 < MAX_LIFE_S:
        if comm(cpid) != "claude":
            return 0
        now = time.time()
        if now - last_server >= SERVER_POLL_S:
            up, last_server = server_up(), now
            last_sig = None                 # re-check the inbox after a server change
        if up:
            try:
                st = INBOX.stat()
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None
            # Re-check on change and every 15 s (the target may change without an inbox write).
            if sig is not None and (sig != last_sig or now - last_check >= 15.0):
                last_sig, last_check = sig, now
                rows = claim_if_target(sid)
                if rows:
                    print(render(rows), file=sys.stderr, flush=True)
                    return 2
        time.sleep(POLL_S)
    return 0


def end(payload: dict) -> int:
    sid = payload.get("session_id")
    if sid:
        update_entry(sid, ended=time.time())
        prune()
    return 0


def status() -> int:
    tgt = target_session()
    for e in sorted(read_entries(), key=lambda e: e.get("last_prompt", 0.0)):
        lk = SESSIONS / f"{e['session_id']}.lock"
        waiting = False
        if lk.exists():
            with lk.open("a+") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh, fcntl.LOCK_UN)
                except OSError:
                    waiting = True
        lp = time.strftime("%H:%M:%S", time.localtime(e["last_prompt"])) if e.get("last_prompt") else "-"
        print(f"{'*' if e['session_id'] == tgt else ' '} {e['session_id']}  kind={e.get('kind', 'claude-code')} "
              f"pid={e.get('pid', e.get('claude_pid'))} alive={alive(e)} waiting={waiting} last_prompt={lp} "
              f"idle={bool(e.get('idle'))} ended={bool(e.get('ended'))}"
              + (f" target={e['target']}" if e.get("target") else ""))
    print(f"preview server up: {server_up()}; * = receives the next question")
    return 0


def register(sid: str, pid: int, active: bool | None, target: str | None) -> int:
    c = comm(pid)
    if not c:
        return 1
    fields = {"pid": pid, "comm": c, "kind": "vscode", "last_seen": time.time(), "ended": None}
    if active is True:
        fields.update(idle=False, last_prompt=time.time())
    elif active is False:
        fields["idle"] = True
    if target is not None:
        fields["target"] = target
    update_entry(sid, **fields)
    prune()
    return 0


def claim_for(sid: str) -> int:
    try:
        rows = claim_if_target(sid)
    except Exception:  # noqa: BLE001
        rows = []
    print(json.dumps(rows))
    return 0


def requeue(ids: list[str]) -> int:
    if not INBOX.exists():
        return 0
    with INBOX.open("r+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rows = [json.loads(l) for l in fh if l.strip()]
        for r in rows:
            if r.get("id") in ids:
                r["status"] = "new"
                r.pop("delivered_to", None)
        fh.seek(0)
        fh.truncate()
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--wait", action="store_true")
    g.add_argument("--end", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--register", metavar="ID")
    g.add_argument("--claim-for", metavar="ID")
    g.add_argument("--requeue", metavar="IDS")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--target")
    a = ap.add_mutually_exclusive_group()
    a.add_argument("--active", action="store_true")
    a.add_argument("--idle", action="store_true")
    args = ap.parse_args()
    if args.status:
        return status()
    if args.register:
        return register(args.register, args.pid or os.getppid(),
                        True if args.active else False if args.idle else None, args.target)
    if args.requeue:
        return requeue(args.requeue.split(","))
    if args.claim_for:
        return claim_for(args.claim_for)
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        return wait(payload) if args.wait else end(payload)
    except Exception:  # noqa: BLE001 - a hook must never disturb the session
        return 0


if __name__ == "__main__":
    sys.exit(main())
