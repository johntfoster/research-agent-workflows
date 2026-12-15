#!/usr/bin/env python3
"""Hand questions asked in the live preview (watch.py) to an agent.

The preview appends each question to .agent-runtime/preview/questions.jsonl with
the selected passage, its TeX source location, section and nearest equation.
Any harness can receive them:

  python3 .agent/shared/tools/preprint_site/ask_inbox.py          # print new questions, mark them read
  python3 .agent/shared/tools/preprint_site/ask_inbox.py --peek   # print without marking
  python3 .agent/shared/tools/preprint_site/ask_inbox.py --all    # every question, newest last

Claude Code receives them automatically: ask_router.py's hooks wake the session
the user used last, and with --hook as a UserPromptSubmit hook any question
still queued is added to the next message the user sends. Both hooks are
installed by sync_agent_workflows.py. The VS Code extension (vscode/) delivers
to other agents. The page also copies a ready-made prompt to the clipboard for
pasting into any chat.

Standard library only; never fails loudly when run as a hook.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from pathlib import Path


def inbox_path() -> Path:
    root = os.environ.get("PREPRINT_SITE_ROOT") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return Path(root) / ".agent-runtime" / "preview" / "questions.jsonl"


def take(path: Path, mark: bool, everything: bool = False) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        rows = [json.loads(l) for l in fh if l.strip()]
        picked = rows if everything else [r for r in rows if r.get("status") == "new"]
        if mark and any(r.get("status") == "new" for r in picked):
            for r in picked:
                r["status"] = "delivered"
            fh.seek(0)
            fh.truncate()
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    return picked


def under_claude_code() -> bool:
    """A Claude Code process (comm "claude") is an ancestor of this hook (tests: ASK_HOOK_HARNESS=claude)."""
    if os.environ.get("ASK_HOOK_HARNESS"):
        return os.environ["ASK_HOOK_HARNESS"] == "claude"
    pid = os.getppid()
    while pid > 1:
        try:
            if Path(f"/proc/{pid}/comm").read_text().strip() == "claude":
                return True
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return sys.platform != "linux"      # without /proc, keep the old behaviour
    return False


def render(rows: list[dict]) -> str:
    parts = []
    for r in rows:
        parts.append(f"[preview question {r['id']}, asked {r['time']}]\n{r['prompt'].rstrip()}")
    return "\n\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--peek", action="store_true", help="do not mark questions as delivered")
    ap.add_argument("--all", action="store_true", help="show every question, not only new ones")
    ap.add_argument("--hook", action="store_true", help="Claude Code UserPromptSubmit hook output")
    ap.add_argument("--json", action="store_true", help="print the records as JSON")
    args = ap.parse_args()
    path = inbox_path()

    if args.hook:
        try:
            sys.stdin.read()          # the hook payload; the inbox does not need it
            if not under_claude_code():   # other harnesses (Copilot) also read .claude/settings.json
                return 0
            rows = take(path, mark=True)
            if rows:
                text = ("The user asked these questions from the manuscript's live HTML preview "
                        "(select text -> Ask). Answer them; each names the TeX source of the passage.\n\n"
                        + render(rows))
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                         "additionalContext": text}}))
        except Exception:  # noqa: BLE001 - a hook must never block the user's message
            pass
        return 0

    rows = take(path, mark=not args.peek and not args.all, everything=args.all)
    if args.json:
        print(json.dumps(rows, indent=1))
    elif rows:
        print(render(rows))
    else:
        print(f"no {'questions' if args.all else 'new questions'} in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
