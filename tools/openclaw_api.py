#!/usr/bin/env python3
"""Minimal OpenClaw client for the shared tools: list sessions and queue one message.

Every call is one run of the installed CLI, `openclaw gateway call METHOD --params JSON
--json`, started without a shell, so message text is only ever JSON data in one argument.
The CLI finds the Gateway and its credentials in its own configuration; this module never
reads, passes or prints them. It asks for no more scope than the method needs:

  sessions.list   operator.read
  chat.send       operator.write

Settings, from the environment:

  PREVIEW_OPENCLAW_CLI      the openclaw program (default: openclaw on PATH)
  PREVIEW_OPENCLAW_AGENT    agent whose sessions may be used (default: react)
  PREVIEW_OPENCLAW_SESSION  session key to use; `start_preview.py --session KEY` replaces it

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

CALL_MS = 10_000            # the CLI's own wait for the Gateway
PROCESS_SECONDS = 25        # start-up plus that wait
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

    def call(self, method: str, params: dict) -> dict:
        data = json.dumps(params)
        if len(data) > MAX_PARAMS:
            raise OpenClawError("the question and its passage are too long to send; select less text",
                                refused=True)
        argv = [self.program, "gateway", "call", method, "--params", data, "--json",
                "--timeout", str(CALL_MS)]
        try:
            res = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 errors="replace", timeout=PROCESS_SECONDS)
        except subprocess.TimeoutExpired:
            raise OpenClawError(f"no answer from the OpenClaw Gateway to {method} in time") from None
        except OSError as exc:
            raise OpenClawError(f"openclaw could not be started: {exc.strerror}") from None
        try:
            value = json.loads(res.stdout)
        except ValueError:
            value = None
        if res.returncode == 0 and isinstance(value, dict) and value.get("ok") is not False:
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
            got = page.get("sessions")
            if not isinstance(got, list):
                raise OpenClawError("the OpenClaw session list has an unknown format")
            rows += got
            seen.update((str(s.get("key")), s) for s in got)
            if not got or not page.get("hasMore"):
                return list(seen.values())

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


def unsuitable(s: dict, agent: str, root: Path, named: bool = False) -> str:
    """Why this session may not receive the checkout's questions; empty if it may.

    A chat that an agent opened for a person (a visible child) counts only when `named`."""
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
    if Path(where).resolve() != root:
        return f"it works in another checkout ({where})"
    if not s.get("sessionId"):
        return "it has no conversation yet"
    return ""


def choose(client: Client, root: Path) -> dict:
    """The named session if there is one, else the only chat open in this checkout.

    Raises, never guesses, when the named one does not fit or when none or several do."""
    rows = client.sessions()
    if client.session_key:
        for s in rows:
            if s.get("key") == client.session_key:
                why = unsuitable(s, client.agent, root, named=True)
                if why:
                    raise OpenClawError(f"the chosen session {client.session_key} cannot be used: {why}")
                return s
        raise OpenClawError(f"the chosen session {client.session_key} was not found among "
                            f"agent {client.agent}'s open sessions")
    fits = [s for s in rows if not unsuitable(s, client.agent, root)]
    if not fits:
        raise OpenClawError(f"no OpenClaw chat of agent {client.agent} is open in {root}; "
                            "open one in this checkout, then ask again")
    if len(fits) > 1:
        raise OpenClawError(f"{len(fits)} OpenClaw chats are open in {root}; choose one with "
                            "start_preview.py --session KEY: " + ", ".join(sorted(s["key"] for s in fits)))
    return fits[0]
