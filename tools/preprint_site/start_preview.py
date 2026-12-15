#!/usr/bin/env python3
"""Start this paper's live preview watcher once, or report the one already running.

    python3 .agent/shared/tools/preprint_site/start_preview.py           # start (or reuse); print the address
    python3 .agent/shared/tools/preprint_site/start_preview.py --status  # running? exit 0 yes, 1 no
    python3 .agent/shared/tools/preprint_site/start_preview.py --stop    # stop a watcher this script started

The watcher (watch.py) runs detached from the caller, so it outlives the agent
turn or terminal that started it, with its output in
.agent-runtime/preview/watch.log and its process id in watch.pid. A watcher is
"running" when the address in .agent-runtime/preview/url answers and reports
this repository; a watcher for another paper on that port does not count.
Arguments after -- go to watch.py (for example -- --build-pdf). Prints the
address on stdout, or JSON with --json. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("PREPRINT_SITE_ROOT") or Path.cwd()).resolve()
PREVIEW = ROOT / ".agent-runtime" / "preview"
URL, PID, LOG = PREVIEW / "url", PREVIEW / "watch.pid", PREVIEW / "watch.log"


def running() -> dict | None:
    """State of this repository's watcher, or None."""
    try:
        url = URL.read_text().strip()
        with urllib.request.urlopen(url.rstrip("/") + "/__state", timeout=1.5) as r:
            state = json.loads(r.read().decode())
    except Exception:  # noqa: BLE001 - no address, no answer or not JSON: not running
        return None
    root = state.get("root")
    if root is not None and Path(root).resolve() != ROOT:
        return None
    return {"url": url, "status": state.get("status"), "message": state.get("message", "")}


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:   # a reused pid must still be our watcher
        return "watch.py" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return True


def start(extra: list[str], timeout: float) -> dict:
    state = running()
    if state:
        return {**state, "started": False}
    if not (ROOT / "site").is_dir():
        raise SystemExit(f"start_preview: {ROOT} has no site/ directory; this is not a preprint-site paper")
    PREVIEW.mkdir(parents=True, exist_ok=True)
    URL.unlink(missing_ok=True)
    log = LOG.open("a")
    log.write(f"\n--- started {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
    log.flush()
    proc = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), *extra], cwd=ROOT,
                            env={**os.environ, "PREPRINT_SITE_ROOT": str(ROOT)},
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)
    log.close()                     # the watcher keeps its own handle
    PID.write_text(f"{proc.pid}\n")
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = running()
        if state:
            return {**state, "started": True, "pid": proc.pid}
        if proc.poll() is not None:
            tail = LOG.read_text().splitlines()[-15:]
            raise SystemExit("start_preview: watch.py exited:\n" + "\n".join(tail))
        time.sleep(0.25)
    raise SystemExit(f"start_preview: no answer from the watcher after {timeout:.0f} s; see {LOG}")


def stop() -> bool:
    try:
        pid = int(PID.read_text())
    except (OSError, ValueError):
        return False
    if pid_alive(pid):
        os.killpg(pid, signal.SIGTERM) if os.getpgid(pid) == pid else os.kill(pid, signal.SIGTERM)
        for _ in range(40):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
    PID.unlink(missing_ok=True)
    URL.unlink(missing_ok=True)
    return True


def main() -> int:
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--timeout", type=float, default=30.0, help="seconds to wait for the server (default 30)")
    args = ap.parse_args(argv)
    if args.stop:
        ok = stop()
        print("stopped" if ok else "no watcher started by start_preview.py")
        return 0 if ok else 1
    if args.status:
        state = running()
        print(json.dumps(state) if args.json else (f"{state['url']} ({state['status']})" if state else "not running"))
        return 0 if state else 1
    state = start(extra, args.timeout)
    print(json.dumps(state) if args.json else state["url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
