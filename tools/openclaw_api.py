#!/usr/bin/env python3
"""Minimal OpenClaw client for the shared tools: find a checkout's chat and queue one message.

Every call is one run of the installed CLI, `openclaw gateway call METHOD --params JSON
--json`, started without a shell, so message text is only ever JSON data in one argument.
The CLI finds the Gateway and its credentials in its own configuration; this module never
reads, passes or prints them. It asks for no more scope than the method needs:

  sessions.list   operator.read
  system-presence operator.read
  chat.send       operator.write

Settings, from the environment:

  PREVIEW_OPENCLAW_CLI      the openclaw program (default: openclaw on PATH)
  PREVIEW_OPENCLAW_AGENT    agent whose sessions may be used (default: react)
  PREVIEW_OPENCLAW_SESSION  session key to pin; start_preview.py --session or --follow replaces it

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CALL_MS = 10_000            # the CLI's own wait for the Gateway
PROCESS_SECONDS = 25        # start-up plus that wait
PRESENCE_SECONDS = 6        # presence only improves the choice, so it may not hold it up
MAX_PARAMS = 120_000        # Linux allows 128 KiB in one argument
PAGE = 200

# Session keys are agent:<agent>:<rest>; these kinds of <rest> are never a person's chat.
MACHINE_KEYS = ("subagent", "cron", "acp", "hook", "harness")
CHATS = ("direct", "dashboard", "main")
# Refusals after which the Gateway has certainly not recorded the message.
NOT_RECORDED = ("session-incarnation-changed", "session-routing-changed")


class OpenClawError(RuntimeError):
    """A failure to show. `refused`: the message was certainly not accepted."""

    def __init__(self, message: str, reason: str = "", refused: bool = False):
        super().__init__(message)
        self.reason = reason
        self.refused = refused


class Client:
    def __init__(self, env=os.environ):
        get = lambda name, default="": env.get(name, "").strip() or default  # noqa: E731
        self.agent = get("PREVIEW_OPENCLAW_AGENT", "react")
        self.session_key = get("PREVIEW_OPENCLAW_SESSION")
        name = get("PREVIEW_OPENCLAW_CLI", "openclaw")
        self.program = shutil.which(name)
        if not self.program:
            raise OpenClawError(f"{name} was not found; put it on PATH or set PREVIEW_OPENCLAW_CLI")
        self.subagent = env.get("OPENCLAW_SUBAGENT_EXEC") == "1"

    def call(self, method: str, params: dict, seconds: float | None = None):
        data = json.dumps(params)
        if len(data) > MAX_PARAMS:
            raise OpenClawError("the question and its passage are too long to send; select less text",
                                refused=True)
        argv = [self.program, "gateway", "call", method, "--params", data, "--json",
                "--timeout", str(CALL_MS)]
        try:
            res = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 errors="replace", timeout=seconds or PROCESS_SECONDS)
        except subprocess.TimeoutExpired:
            raise OpenClawError(f"no answer from the OpenClaw Gateway to {method} in time") from None
        except OSError as exc:
            raise OpenClawError(f"openclaw could not be started: {exc.strerror}") from None
        try:
            value = json.loads(res.stdout)
        except ValueError:
            value = None
        if res.returncode == 0 and (isinstance(value, list) or isinstance(value, dict) and value.get("ok") is not False):
            return value
        err = value.get("error") if isinstance(value, dict) else None
        if not isinstance(err, dict):       # never repeat unknown output: it is not ours to vouch for
            raise OpenClawError(f"openclaw gateway call {method} failed (exit {res.returncode})")
        reason = str((err.get("details") or {}).get("reason") or "") if isinstance(err.get("details"), dict) else ""
        answered = err.get("type") == "gateway_request_error"
        message = re.sub(r"(wss?://)[^\s/@]*@", r"\1", str(err.get("message") or "unknown error"))
        message = re.sub(r"(wss?://[^\s?#]*)[?#]\S*", r"\1", message)
        raise OpenClawError(f"OpenClaw: {message}", reason,
                            answered and (err.get("retryable") is True or reason in NOT_RECORDED))

    def sessions(self) -> list[dict]:
        rows: list[dict] = []
        seen: dict[str, dict] = {}      # a row can move between pages while they are read
        while True:
            page = self.call("sessions.list", {"agentId": self.agent, "archived": False,
                                               "limit": PAGE, "offset": len(rows)})
            got = page.get("sessions") if isinstance(page, dict) else None
            if not isinstance(got, list):
                raise OpenClawError("the OpenClaw session list has an unknown format")
            rows += got
            seen.update((str(s.get("key")), s) for s in got)
            if not got or not page.get("hasMore"):
                return list(seen.values())

    def open_chats(self) -> dict[str, list[tuple[str, float]]]:
        """Session key -> (person, time of last activity) of each dashboard window showing it now.

        Empty when presence is unavailable or has an unknown format. Nothing else of the
        presence data (names, addresses, devices) leaves this function."""
        try:
            rows = self.call("system-presence", {}, PRESENCE_SECONDS)
        except OpenClawError:
            return {}
        found: dict[str, list[tuple[str, float]]] = {}
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or r.get("clientId") != "openclaw-control-ui" or r.get("reason") == "disconnect":
                continue
            user, keys = r.get("user"), r.get("watchedSessions")
            person = str(user.get("id") or "") if isinstance(user, dict) else ""
            for key in keys if isinstance(keys, list) else []:
                if isinstance(key, str):
                    found.setdefault(key, []).append((person, number(r.get("connectionLastActivityAt"))))
        return found

    def send(self, key: str, session_id: str, message: str, message_id: str) -> dict:
        """Queue `message` as its own turn after any running one.

        The Gateway runs one idempotencyKey once, so repeating this call is safe. The session
        ID keeps a retry out of a conversation that was reset under the same key. Command
        text in `message` is live for this sender: pass untrusted text through plain_text().
        (The field that switches commands off needs operator.admin, which is never asked for.)"""
        if self.subagent:                   # the CLI refuses this too; say what to do about it
            raise OpenClawError("the preview was started by an OpenClaw subagent, which may not message other "
                                "sessions; start it from your own terminal or main chat", refused=True)
        return self.call("chat.send", {
            "sessionKey": key, "sessionId": session_id, "expectedSessionId": session_id,
            "message": message, "idempotencyKey": message_id, "queueMode": "followup"})


# OpenClaw acts on /name after white space or at the start (/model, /status, model aliases),
# and on $name with a lowercase letter unless a backslash escapes it (skills).
COMMAND = re.compile(r"(?<![^\s\ufeff])/(?=[^\s/])")
SKILL = re.compile(r"(?<!\\)((?:\\\\)*\$)(?=[-A-Za-z0-9_:]*[a-z])")


def plain_text(text: str) -> str:
    """`text` with nothing the Gateway would act on: one space after such a slash or dollar.

    "/model x" becomes "/ model x" and "$x$" becomes "$ x$", which is the same TeX. Control
    characters, which the Gateway refuses or drops, are removed first."""
    text = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
    return SKILL.sub(r"\1 ", COMMAND.sub("/ ", text))


def title(s: dict) -> str:
    return str(s.get("displayName") or s.get("label") or "untitled chat")


def checkouts(root: Path) -> list[Path]:
    """This checkout and, if it is a linked git worktree, the repository's main one.

    A revision is previewed from a worktree of its own, while the chat about the paper works in the main
    checkout. The reverse does not hold: the main checkout's questions never go to a worktree's chat."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--show-toplevel",
                              "--git-common-dir"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return [root]
    top, _, common = out.stdout.strip().partition("\n")
    if out.returncode or Path(top).resolve() != root or Path(common).name != ".git":
        return [root]
    main = Path(common).resolve().parent
    return [root] if main == root else [root, main]


def unsuitable(s: dict, agent: str, root: Path, named: bool = False) -> str:
    """Why this session may not receive the checkout's questions; empty if it may.

    A chat that an agent opened for a person (a visible child) counts only when `named`:
    pinned, or open in a dashboard window."""
    parts = str(s.get("key") or "").split(":")
    if parts[0] != "agent" or len(parts) < 3 or parts[1] != agent or s.get("agentId") not in (None, agent):
        return f"it does not belong to agent {agent}"
    if s.get("archived"):
        return "it is archived"
    if parts[2] == "subagent" or s.get("subagentRole") or s.get("classification") == "subagent":
        return "it is a subagent"
    if not named and (s.get("spawnedBy") or s.get("spawnDepth") or s.get("createdVia") == "spawn"):
        return "another session started it"
    if (s.get("isBackground") or parts[2] in MACHINE_KEYS or s.get("createdVia") in ("cron", "run")
            or s.get("kind") != "direct" or s.get("classification") not in CHATS):
        return "it is an automation run or not a direct chat"
    where = s.get("workspaceDir")
    if not where:
        return "it is not tied to a checkout"
    if Path(where).resolve() != root and Path(where).resolve() not in checkouts(root):
        return f"it works in another checkout ({where})"
    if not s.get("sessionId"):
        return "it has no conversation yet"
    return ""


def number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def used(s: dict) -> float:
    """When a person last used this chat, as far as the session list tells.

    lastInteractionAt also moves when another session sends a message, and lastReadAt when a
    run ends in a chat on screen. The earlier one needs a person: an agent's message to a
    chat nobody has opened since does not make it recent."""
    times = [number(s.get(k)) for k in ("lastInteractionAt", "lastReadAt") if s.get(k)]
    return min(times, default=0.0)


def owner(s: dict) -> str:
    who = s.get("owner")
    who = who.get("actor") if isinstance(who, dict) else s.get("createdActor")
    return str(who.get("id") or "") if isinstance(who, dict) else ""


def shown_now(s: dict, opened: dict) -> float | None:
    """Last activity in a window where the chat's owner has it open; None if there is none.

    A window of somebody known to be another person does not count."""
    mine = owner(s)
    times = [at for person, at in opened.get(s.get("key"), []) if not (mine and person and person != mine)]
    return max(times, default=None)


def choose(client: Client, root: Path, shown: str = "") -> dict:
    """The chat for a question asked now, one that works in this checkout or, for a linked
    worktree, in the repository's main one.

    `shown`, the chat the Ask box named, if it still fits; else the pinned one, which must
    fit; else the chat open in a dashboard window, the most recently used window first; else
    the chat a person used last. Raises when there is none."""
    with ThreadPoolExecutor(1) as pool:
        presence = None if shown or client.session_key else pool.submit(client.open_chats)
        rows = client.sessions()
        opened = presence.result() if presence else None
    named = [s for s in rows if not unsuitable(s, client.agent, root, named=True)]
    for s in named:
        if s["key"] == shown:
            return s
    if client.session_key:
        for s in rows:
            if s.get("key") == client.session_key:
                why = unsuitable(s, client.agent, root, named=True)
                if why:
                    raise OpenClawError(f"the chosen session {client.session_key} cannot be used: {why}")
                return s
        raise OpenClawError(f"the chosen session {client.session_key} was not found among "
                            f"agent {client.agent}'s open sessions")
    if opened is None:
        opened = client.open_chats()
    visible = [(at, used(s), s["key"], s) for s in named if (at := shown_now(s, opened)) is not None]
    if visible:
        return max(visible, key=lambda v: v[:3])[3]
    fits = [s for s in named if not unsuitable(s, client.agent, root)]
    if not fits:
        raise OpenClawError(f"no OpenClaw chat of agent {client.agent} works in {root}; "
                            "open one in this checkout, then ask again")
    return max(fits, key=lambda s: (Path(s["workspaceDir"]).resolve() == root, used(s), s["key"]))
