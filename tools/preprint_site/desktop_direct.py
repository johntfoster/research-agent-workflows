"""The preview's direct desktop route: dictation and Ctrl-click over SSH, with no OpenCode plugin.

watch.py uses this module only when PREVIEW_DESKTOP_ROUTE=direct. The preview server then
runs Hex, and opens a terminal window with the editor, on the desktop machine (where the
browser, the microphone and the screen are) through its own SSH access to it. It never
writes the request files the OpenCode plugins poll, so an installed plugin cannot act on
the same click. Settings, all from the server's environment (machine names and paths are
never tracked):

  PREVIEW_DESKTOP_ROUTE     plugin (default) or direct
  PREVIEW_DESKTOP_HOST      ssh destination of the desktop, from the server (required for direct)
  PREVIEW_DESKTOP_HEX       hex program there (default: hex on its PATH or in ~/.local/bin)
  PREVIEW_DESKTOP_TERMINAL  terminal command there that takes a program and its arguments,
                            e.g. "foot" or "gnome-terminal --" (default: the first one found)
  PREVIEW_SERVER_HOST       ssh destination of this server, from the desktop (default: its host name)
  PREVIEW_ALLOW_HOSTS       further names, comma separated, the page may be opened under
  PREVIEW_ALLOW_ORIGINS     exact origins (https://name:port), comma separated, whose proxy
                            rewrites Host, such as an OpenClaw portal's
  PREVIEW_EDITOR            as for the plugin route

What the page can influence: one of three fixed dictation actions, and which existing TeX
source line is opened. Scripts are constants sent on the standard input of `bash -s`; their
arguments are quoted so that fish and POSIX login shells read them alike. Every remote call
has a time limit on both machines. Standard library only.
"""
from __future__ import annotations

import ipaddress
import os
import queue
import re
import shlex
import shutil
import signal
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ACTIONS = ("start", "stop", "cancel")
HOST = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]*")      # never an ssh option, never shell syntax
SSH = ["ssh", "-T", "-a", "-x", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
       "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]


class DesktopError(Exception):
    """A failure to show on the page. `timed_out`: the remote command may still have acted."""

    def __init__(self, message: str, timed_out: bool = False):
        super().__init__(message)
        self.timed_out = timed_out


# Both scripts are functions called on the last line: bash has read all of its standard
# input before anything runs, so no command can swallow the rest of the script.
HEX_SCRIPT = r"""
main() {
  local hex=$1 seconds=$2 action=$3; shift 3
  PATH="$PATH:$HOME/.local/bin"
  if ! command -v "$hex" >/dev/null; then echo "hex was not found on the desktop" >&2; exit 127; fi
  exec timeout -k 2 "$seconds" "$hex" dictation "$action" "$@" </dev/null
}
main "$@"
"""

# Arguments: the number of terminal words (0: pick one), those words, then the program to
# run in the window. The graphical session is discovered on each call.
OPEN_SCRIPT = r"""
main() {
  local n=$1 key value sock t log pid rc i hold; shift
  local -a term=("${@:1:n}"); shift "$n"
  PATH="$PATH:$HOME/.local/bin"
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  while IFS='=' read -r key value; do
    case $value in "\$'"*) continue ;; esac
    case $key in
      WAYLAND_DISPLAY|DISPLAY|XAUTHORITY|SWAYSOCK|SSH_AUTH_SOCK|DBUS_SESSION_BUS_ADDRESS|XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE)
        export "$key=$value" ;;
    esac
  done < <(timeout 3 systemctl --user show-environment 2>/dev/null </dev/null)
  case ${WAYLAND_DISPLAY:-} in /*) sock=$WAYLAND_DISPLAY ;; *) sock=$XDG_RUNTIME_DIR/${WAYLAND_DISPLAY:-none} ;; esac
  if [ ! -S "$sock" ]; then
    unset WAYLAND_DISPLAY
    for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
      if [ -S "$sock" ]; then export WAYLAND_DISPLAY="${sock##*/}"; fi
    done
  fi
  if [ -z "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
    echo "no graphical session is running on the desktop" >&2; exit 1
  fi
  if [ "$n" -eq 0 ]; then
    for t in kitty foot alacritty gnome-terminal xterm; do
      command -v "$t" >/dev/null || continue
      case $t in gnome-terminal) term=("$t" --) ;; alacritty|xterm) term=("$t" -e) ;; *) term=("$t") ;; esac
      break
    done
    if [ "${#term[@]}" -eq 0 ]; then echo "no terminal found on the desktop; set PREVIEW_DESKTOP_TERMINAL" >&2; exit 1; fi
  elif ! command -v "${term[0]}" >/dev/null; then
    echo "terminal ${term[0]} was not found on the desktop" >&2; exit 1
  fi
  # A failed connection or a missing editor keeps the window open with its message.
  hold='"$@"; rc=$?; if [ "$rc" -ge 125 ]; then printf "\nThe editor did not start (exit %s). Press Enter to close.\n" "$rc"; read -r _; fi; exit "$rc"'
  log=$(mktemp) || exit 1
  setsid "${term[@]}" bash -c "$hold" preview-open "$@" </dev/null >"$log" 2>&1 &
  pid=$!
  for i in 1 2 3 4 5 6 7 8 9 10; do sleep 0.1; kill -0 "$pid" 2>/dev/null || break; done
  rc=0
  if ! kill -0 "$pid" 2>/dev/null; then wait "$pid"; rc=$?; fi
  if [ "$rc" -ne 0 ]; then echo "the terminal closed at once (exit $rc): $(tail -n 1 "$log")" >&2; fi
  rm -f "$log"
  [ "$rc" -eq 0 ] || exit 1
}
main "$@"
"""


def quote(word: str) -> str:
    """One word that fish and POSIX shells both read literally.

    shlex.quote is not enough: inside single quotes fish reads \\\\ and \\' as escapes. Here
    single quotes and backslashes are never inside single quotes."""
    if any(ord(c) < 32 or ord(c) == 127 for c in word):
        raise DesktopError("a control character in a path or setting was refused")
    parts = re.split(r"(['\\])", word)
    return "".join({"'": '"\'"', "\\": "\\\\"}.get(p, f"'{p}'") for p in parts if p) or "''"


def command_line(words: list[str]) -> str:
    return " ".join(quote(w) for w in words)


def last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


def source_file(root: Path, file: str, line: int) -> tuple[Path, int]:
    """The located source as a real .tex file inside the repository, and a line it has."""
    if isinstance(line, bool) or not isinstance(line, int) or line < 1:
        raise DesktopError("not a positive line number")
    if not isinstance(file, str) or not file or "\0" in file or Path(file).is_absolute():
        raise DesktopError("not a path inside the repository")
    root = root.resolve()
    try:
        path = (root / file).resolve(strict=True)        # follows symlinks and ..
    except (OSError, RuntimeError):
        raise DesktopError("the source file does not exist") from None
    if not path.is_relative_to(root) or path.suffix != ".tex" or not path.is_file():
        raise DesktopError("not a TeX source inside the repository")
    if line > len(path.read_text(errors="replace").splitlines()):
        raise DesktopError("the source file has no such line")
    return path, line


def names(value: str) -> set[str]:
    return {v.strip().lower() for v in value.split(",") if v.strip()}


def clean_origin(url: str) -> str:
    """scheme://host[:port] of an address, as browsers send it; path, query and token are dropped."""
    try:
        u = urlsplit(url.strip())
        host, port = (u.hostname or ""), u.port
    except ValueError:
        host = ""
    if not host or u.scheme not in ("http", "https") or not re.fullmatch(r"[a-z0-9.:-]+", host):
        raise ValueError("an origin must look like https://name:port")
    host = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{host}" + (f":{port}" if port and port != {"http": 80, "https": 443}[u.scheme] else "")


def same_site(headers, allowed: set[str], origins: set[str] = frozenset()) -> str:
    """'' when the request comes from the preview's own page, else why it is refused.

    The direct route can turn on a microphone, so another web page must not reach it: a
    cross-site POST carries a foreign Origin, and a public name rebound to this address
    shows in Host. Addresses, localhost and names without a dot cannot be rebound.
    `origins`: exact origins of a proxy that sends its own Host, such as an OpenClaw portal."""
    host = (headers.get("Host") or "").strip().lower()
    try:
        name = urlsplit("//" + host).hostname or ""
    except ValueError:
        name = ""
    try:
        ipaddress.ip_address(name)
        known = True
    except ValueError:
        known = bool(name) and ("." not in name or name in allowed)
    if not known:
        return f"the preview does not accept the host name {name or '(none)'}; add it to PREVIEW_ALLOW_HOSTS"
    origin = headers.get("Origin")
    if origin is not None and origin not in origins and urlsplit(origin).netloc.lower() != host:
        return f"request from another site ({origin[:100]}); for an OpenClaw portal, run start_preview.py --portal URL"
    return ""


class DirectDesktop:
    """Runs dictation and editor windows on the desktop; one per preview server."""

    # Seconds each remote command may take there; this side allows GRACE more for ssh.
    SECONDS = {"start": 10, "stop": 70, "cancel": 10, "open": 10}
    GRACE = 10
    START_EXPIRES = 8        # a start that waited longer in the queue is dropped, not run late

    def __init__(self, root: Path, host: str, hex_program: str = "hex", terminal: str = "",
                 server_host: str = "", allow_hosts: str = ""):
        self.root = root.resolve()
        self.host, self.hex = host, hex_program or "hex"
        self.server_host = server_host or socket.gethostname()
        for name, value in (("PREVIEW_DESKTOP_HOST", self.host), ("PREVIEW_SERVER_HOST", self.server_host)):
            if not HOST.fullmatch(value):
                raise ValueError(f"{name} must be an ssh destination (host or user@host), not {value!r}")
        self.terminal = shlex.split(terminal)
        self.allowed = names(allow_hosts)
        self.lock = threading.Lock()
        self.current: dict = {}
        self.jobs: queue.Queue = queue.Queue(maxsize=6)
        self.opening = threading.Lock()
        threading.Thread(target=self.work, daemon=True).start()

    # ---- the remote call
    def remote(self, script: str, args: list[str], seconds: float) -> tuple[int, str, str]:
        """Run a constant script on the desktop, `seconds` + GRACE at most: (exit code, stdout, stderr)."""
        cmd = [*SSH, self.host, "bash -s -- " + command_line(args)]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, errors="replace", start_new_session=True)
        except OSError as exc:
            raise DesktopError(f"could not run ssh: {exc.strerror}") from None
        try:
            out, err = proc.communicate(script, timeout=seconds + self.GRACE)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)       # with any proxy command it started
            try:
                proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise DesktopError(f"{self.host} did not answer in time", timed_out=True) from None
        if proc.returncode == 255:
            raise DesktopError(f"could not reach {self.host}: {last_line(err) or 'ssh failed'}")
        return proc.returncode, out, err

    # ---- dictation: the page posts an action and polls the state of its id
    def state(self) -> dict:
        with self.lock:
            return dict(self.current)

    def report(self, rid: str, state: str, **more) -> None:
        with self.lock:
            self.current = {"id": rid, "state": state, **more, "epoch_ms": int(time.time() * 1000)}

    def dictate(self, payload: dict) -> dict:
        """Queue one action and return at once. `wait_ms`: how long its answer can take."""
        action = payload.get("action")
        if action not in ACTIONS:
            return {"error": f"unknown action {str(action)[:40]!r}"}
        req = {"id": uuid.uuid4().hex[:8], "action": action, "epoch_ms": int(time.time() * 1000),
               "wait_ms": int(1000 * (self.SECONDS[action] + self.GRACE + self.START_EXPIRES + 2))}
        try:
            self.jobs.put_nowait((req["id"], action, time.monotonic()))
        except queue.Full:
            return {"error": "the desktop is still busy with earlier requests"}
        return req

    def work(self) -> None:
        """One action at a time, in order: a cancel always follows the start it cancels."""
        while True:
            rid, action, asked = self.jobs.get()
            try:
                if action == "start" and time.monotonic() - asked > self.START_EXPIRES:
                    raise DesktopError("the desktop was busy; try again")
                self.act(rid, action)
            except Exception as exc:  # noqa: BLE001 - shown on the page; the worker must survive
                self.report(rid, "error", error=str(exc) or type(exc).__name__)
                if action == "start" and getattr(exc, "timed_out", False):
                    try:                       # it may have started after all: leave no open microphone
                        self.hex_run("cancel")
                    except DesktopError:
                        pass
            finally:
                self.jobs.task_done()

    def hex_run(self, action: str) -> tuple[int, str]:
        seconds = self.SECONDS[action]
        extra = ["--print"] if action == "stop" else []
        code, out, err = self.remote(HEX_SCRIPT, [self.hex, str(seconds), action, *extra], seconds)
        if code in (124, 137):
            raise DesktopError("no answer in time", timed_out=True)
        if code == 3:
            raise DesktopError(f"not running on {self.host}; open it there")
        if code != 0 and not (action == "stop" and code == 4):
            raise DesktopError(last_line(err) or last_line(out) or f"hex exited with code {code}")
        return code, out

    def act(self, rid: str, action: str) -> None:
        if action == "stop":
            self.report(rid, "transcribing")
        code, out = self.hex_run(action)
        if action == "start":
            self.report(rid, "listening")
        elif action == "cancel":
            self.report(rid, "cancelled")
        elif code == 4:
            self.report(rid, "no-speech")
        else:
            self.report(rid, "done", text=out.strip())

    # ---- Ctrl-click
    def open(self, file: str, line: int, editor: list[str]) -> None:
        """Open `file` at `line` in a new terminal window on the desktop, editing it here."""
        path, line = source_file(self.root, file, line)
        program = shutil.which(editor[0]) if editor else None
        if not program:
            raise DesktopError("the editor was not found on the preview server; set PREVIEW_EDITOR to its full path")
        # The terminal's own TERM entry may be missing on the server; this one never is.
        edit = ["env", "-C", str(self.root), "TERM=xterm-256color", "COLORTERM=truecolor",
                os.path.abspath(program), *editor[1:], f"+{line}", str(path)]
        window = ["ssh", "-t", "-o", "ConnectTimeout=10", self.server_host, command_line(edit)]
        if not self.opening.acquire(blocking=False):
            raise DesktopError("still opening the previous one")
        try:
            code, out, err = self.remote(OPEN_SCRIPT, [str(len(self.terminal)), *self.terminal, *window],
                                         self.SECONDS["open"])
        finally:
            self.opening.release()
        if code != 0:
            raise DesktopError(last_line(err) or f"the terminal launch exited with code {code}")


def from_environment(root: Path, env=os.environ) -> DirectDesktop | None:
    """The configured direct route, or None for the plugin route (the default)."""
    route = env.get("PREVIEW_DESKTOP_ROUTE", "").strip().lower() or "plugin"
    if route == "plugin":
        return None
    if route != "direct":
        raise ValueError(f"PREVIEW_DESKTOP_ROUTE must be plugin or direct, not {route!r}")
    get = lambda name: env.get(name, "").strip()  # noqa: E731
    if not get("PREVIEW_DESKTOP_HOST"):
        raise ValueError("PREVIEW_DESKTOP_ROUTE=direct needs PREVIEW_DESKTOP_HOST, the desktop's ssh destination")
    return DirectDesktop(root, get("PREVIEW_DESKTOP_HOST"), get("PREVIEW_DESKTOP_HEX"),
                         get("PREVIEW_DESKTOP_TERMINAL"), get("PREVIEW_SERVER_HOST"), get("PREVIEW_ALLOW_HOSTS"))
