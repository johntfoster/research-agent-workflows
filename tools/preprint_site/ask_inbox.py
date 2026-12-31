#!/usr/bin/env python3
"""Read the questions asked in the live preview (watch.py).

The preview appends each question to .agent-runtime/preview/questions.jsonl with
the selected passage, its TeX source location, section, nearest equation and
page/anchor, and queues it in the project's OpenCode session or OpenClaw chat
(ask_router.py).
This script is the fallback view of that file, for any agent or person:

  python3 .agent/shared/tools/preprint_site/ask_inbox.py          # print undelivered questions, mark them read
  python3 .agent/shared/tools/preprint_site/ask_inbox.py --peek   # print without marking
  python3 .agent/shared/tools/preprint_site/ask_inbox.py --all    # every question, newest last

Standard library only.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from pathlib import Path


def inbox_path() -> Path:
    root = os.environ.get("PREPRINT_SITE_ROOT") or os.getcwd()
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


def render(rows: list[dict]) -> str:
    parts = []
    for r in rows:
        note = ""
        if r.get("openclaw") and not r.get("message"):      # sent, but the outcome was never confirmed
            note = f"\n(may already have arrived in OpenClaw session {r['openclaw'].get('key')}; check there first)"
        parts.append(f"[preview question {r['id']}, asked {r['time']}]{note}\n{r['prompt'].rstrip()}")
    return "\n\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--peek", action="store_true", help="do not mark questions as delivered")
    ap.add_argument("--all", action="store_true", help="show every question, not only new ones")
    ap.add_argument("--json", action="store_true", help="print the records as JSON")
    args = ap.parse_args()
    path = inbox_path()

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
