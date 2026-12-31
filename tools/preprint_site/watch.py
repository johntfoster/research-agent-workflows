#!/usr/bin/env python3
"""Live preview of the HTML preprint: rebuild it whenever the PDF build changes.

The preview follows the PDF that will be submitted. The watcher never typesets
the manuscript on its own initiative; it waits for the PDF build (latexmk -pvc for
a person, or an agent's latexmk run) to finish, then renders the
HTML from that build's aux, bbl and line breaks. With --build-pdf it runs
latexmk itself when a source file is saved.

    python3 .agent/shared/tools/preprint_site/watch.py            # from the paper root
    then open the printed address (http://127.0.0.1:8765/) in any browser; on a
    remote machine use an SSH port forward, a tailnet address (--host) or the
    Codespace's forwarded port.

When it rebuilds (see watch_loop): after a unit of work, not after every save.
The PDF build is the end of a unit - latexmk -pvc's rebuild on save for a
person, one PDF build after a batch of edits for an agent - and an agent can
also call `watch.py --request`, or wrap a multi-file edit in `--hold` ...
`--release`. Changes that keep arriving are settled (--settle), capped
(--max-wait) and spaced (--cooldown, at least twice the last build); an
unchanged manuscript is not re-rendered; with no preview page open the preview
is only marked out of date; builds run at low CPU priority.

The page reloads itself after every rebuild and keeps its scroll position. A
badge in the corner shows the state (waiting, on hold, out of date, building,
updated) or the build error; the last good preview stays up when a build fails.

Selecting text in the preview shows an "Ask" button: the question, the selected
passage, its TeX source lines and the page/anchor go to
.agent-runtime/preview/questions.jsonl, and the server (never the browser)
queues them in the project's live OpenCode session, or its OpenClaw chat with
PREVIEW_QUESTION_TARGET=openclaw (ask_router.py). A question
that cannot be delivered stays queued and the page copies the prompt instead.

Ctrl-click (Cmd-click) on a word or equation posts /__open: the server locates the
word (by the words around it) or the equation's \\label in the TeX sources and writes
.agent-runtime/preview/open-request.json, which the OpenCode desktop plugin
opencode-plugins/tex-source-open watches and opens at that line in the session's
side panel.

That plugin and hex-dictate (the Ask box's microphone) need the OpenCode desktop app.
With PREVIEW_DESKTOP_ROUTE=direct the server does both over SSH instead, for a page in
any browser, and writes neither request file (desktop_direct.py lists the settings).

With a diff baseline (--baseline <ref>, or research-project.yml review.baseline)
the server also serves a marked copy under /marked/ (review_diff.py: latexdiff
through the same tex4ht pipeline), rebuilt after each clean rebuild; the page
switches between Clean and Marked and steps through the changes.

Everything is written under .agent-runtime/preview/ (or --dir); site/manuscript,
the published render, is never touched. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import fcntl
import hashlib
import http.server
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ask_router  # noqa: E402
import desktop_direct  # noqa: E402
from siteconfig import CONFIG, ROOT, SITE, TOOLS  # noqa: E402

PREVIEW_ASSETS = TOOLS / "preview"
INJECT = ('<link rel="stylesheet" href="/__preview/preview.css">'
          '<script src="/__preview/preview.js" defer></script>')


def default_dir() -> Path:
    return ROOT / ".agent-runtime" / "preview"


def review_config() -> dict:
    """research-project.yml review: {baseline, annotations}. Read by the local preview only;
    the public site build (build_site.py) never reads it."""
    try:
        manifest = json.loads((ROOT / "research-project.yml").read_text())   # JSON subset of YAML
    except (OSError, ValueError):
        return {}
    review = manifest.get("review") if isinstance(manifest, dict) else None
    return review if isinstance(review, dict) else {}


def review_baseline(cli: str | None) -> str:
    """The marked view's baseline: --baseline, else research-project.yml review.baseline, else ''."""
    if cli is not None:
        return cli.strip()
    base = review_config().get("baseline")
    return base.strip() if isinstance(base, str) else ""


def review_annotations(cli: str | None) -> Path | None:
    """The private explanation sidecar: --annotations, else review.annotations (under .agent-runtime/)."""
    if cli:
        return Path(cli).resolve()
    rel = review_config().get("annotations")
    if not isinstance(rel, str) or not rel.startswith(".agent-runtime/") or ".." in Path(rel).parts:
        return None
    return ROOT / rel


# ---------------------------------------------------------------- watching

def snapshot(paths) -> dict:
    out = {}
    for p in paths:
        try:
            out[str(p)] = p.stat().st_mtime_ns
        except FileNotFoundError:
            out[str(p)] = None
    return out


def walk(dirs, suffixes=None) -> list[Path]:
    files = []
    for d in dirs:
        d = Path(d)
        if d.is_file():
            files.append(d)
            continue
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(d).parts):
                if suffixes is None or p.suffix in suffixes:
                    files.append(p)
    return files


def tex_sources() -> list[Path]:
    """The main file, every file it inputs, the bibliography and the macros."""
    import render_manuscript as rm
    main = ROOT / CONFIG["main_tex"]
    files = [main]
    try:
        files += [ROOT / f"{name}.tex" for name in rm.active_sections(main.read_text())]
    except Exception:  # noqa: BLE001 - a half-saved main file must not stop the watcher
        pass
    for key in ("bib", "macros_tex"):
        if CONFIG.get(key):
            files.append(ROOT / CONFIG[key])
    return files


def site_inputs() -> list[Path]:
    """Files that change the site but not the manuscript render."""
    dirs = [SITE / "site.json", SITE / "data", SITE / "static", TOOLS / "static",
            TOOLS / "build_site.py"]
    if CONFIG.get("examples_dir"):
        dirs.append(ROOT / CONFIG["examples_dir"])
    return walk(dirs)


# ---------------------------------------------------------------- building

HOLD_EXPIRY = 600          # seconds after which a forgotten hold file is ignored


def hold_file(out: Path) -> Path:
    return out / "hold"


def request_file(out: Path) -> Path:
    return out / "rebuild-request"


def hold_active(out: Path) -> bool:
    try:
        return time.time() - hold_file(out).stat().st_mtime < HOLD_EXPIRY
    except FileNotFoundError:
        return False


def render_inputs_key(build_dir: Path, main: str) -> str:
    """Everything the manuscript render reads. Same key, same render: skip it."""
    h = hashlib.sha256()
    import render_manuscript as rm
    sources = tex_sources()
    files = sources + [build_dir / f"{main}.aux", build_dir / f"{main}.bbl"]
    # Figures: a regenerated plot changes the page without changing the aux.
    files += rm.figure_files([str(p.relative_to(ROOT))[:-4] for p in sources
                              if p.suffix == ".tex" and p.is_relative_to(ROOT)])
    files += [TOOLS / n for n in ("render_manuscript.py", "texbreaks.py", "texbreaks.lua", "siteconfig.py")]
    files.append(SITE / "site.json")
    for p in files:
        h.update(str(p).encode())
        try:
            h.update(p.read_bytes())
        except FileNotFoundError:
            h.update(b"-")
    return h.hexdigest()


class Builder:
    def __init__(self, out: Path, build_pdf: bool):
        self.out = out
        self.build_pdf = build_pdf
        self.build_dir = ROOT / CONFIG["build_dir"]
        self.main = Path(CONFIG["main_tex"]).stem
        self.state = {"version": 0, "status": "starting", "message": "", "when": ""}
        self.cond = threading.Condition()
        self.lock = threading.Lock()
        self.clients = 0
        self.last_client = time.monotonic()    # when a preview page last connected or left
        self.requested = threading.Event()
        self.last_duration = 0.0
        self.last_finish = self.last_finish_wall = 0.0
        key = out / "render-key"
        self.render_key = key.read_text().strip() if key.exists() and (out / "manuscript" / "body.html").exists() else ""
        self.nice = ["nice", "-n", "10"] if shutil.which("nice") else []
        self.baseline = ""
        self.annotations: Path | None = None
        self.marked_lock = threading.Lock()
        self.marked_wanted = threading.Event()
        self.marked_key = ""
        self.state["marked"] = None
        self.marked_version = 0

    def letter(self) -> Path | None:
        """The response letter named in the sidecar, if it is a file under .agent-runtime/."""
        try:
            rel = json.loads(self.annotations.read_text()).get("response_letter") if self.annotations else ""
        except (OSError, ValueError):
            return None
        if not isinstance(rel, str) or not rel:
            return None
        f = (ROOT / rel).resolve()
        private = (ROOT / ".agent-runtime").resolve()
        return f if f.is_file() and f.is_relative_to(private) else None

    # ---- the marked (latexdiff) view: rebuilt after the clean one, may lag behind it
    def marked_state(self, **kw) -> None:
        with self.cond:
            m = dict(self.state.get("marked") or {})
            m.update(kw)
            self.state = {**self.state, "marked": m}
            self.cond.notify_all()

    def marked_loop(self) -> None:
        while True:
            self.marked_wanted.wait()
            self.marked_wanted.clear()
            self.rebuild_marked()

    def rebuild_marked(self) -> None:
        with self.marked_lock:
            mdir = self.out / "marked"
            side = b""
            if self.annotations and self.annotations.is_file():
                side = self.annotations.read_bytes()
            key = hashlib.sha256((self.baseline + self.render_key + render_inputs_key(
                self.build_dir, self.main)).encode() + side
                + (TOOLS / "review_diff.py").read_bytes()               # a new marking rebuilds too
                + (TOOLS / "build_site.py").read_bytes()                # and a new page template or asset
                + b"".join(p.read_bytes() for p in sorted((TOOLS / "static").glob("*")) if p.is_file())
                ).hexdigest()
            if key == self.marked_key and (self.out / "marked-site").exists():
                return
            self.marked_state(status="building", baseline=self.baseline)
            try:
                extra = ["--annotations", str(self.annotations)] if self.annotations and \
                    self.annotations.is_file() else []
                res = self.run([sys.executable, str(TOOLS / "review_diff.py"), "--baseline", self.baseline,
                                "--output", str(mdir), "--pdf", *extra], "marked copy")
                new = self.out / "marked-site.new"
                shutil.rmtree(new, ignore_errors=True)
                self.run([sys.executable, str(TOOLS / "build_site.py"), "--manuscript",
                          str(mdir / "manuscript"), "--output", str(new), "--local-review"],
                         "marked site build")
                live, old = self.out / "marked-site", self.out / "marked-site.old"
                shutil.rmtree(old, ignore_errors=True)
                if live.exists():
                    live.rename(old)
                new.rename(live)
                shutil.rmtree(old, ignore_errors=True)
                info = json.loads((mdir / "review.json").read_text())
                self.marked_key = key
                self.marked_version += 1
                self.marked_state(status="updated", version=self.marked_version, **info,
                                  note=res.stdout.strip().splitlines()[-1:] and res.stdout.strip().splitlines()[-1])
                print(f"[{dt.datetime.now():%H:%M:%S}] marked view updated", flush=True)
            except Exception as exc:  # noqa: BLE001 - the last good marked view stays up
                self.marked_state(status="error", message=str(exc)[-600:])
                print(f"[{dt.datetime.now():%H:%M:%S}] marked view failed: {exc}", flush=True)

    def publish(self, status: str, message: str = "", bump: bool = False) -> None:
        with self.cond:
            if not bump and self.state["status"] == status and self.state["message"] == message:
                return
            self.state = {"version": self.state["version"] + (1 if bump else 0),
                          "status": status, "message": message,
                          "when": dt.datetime.now().strftime("%H:%M:%S"),
                          "marked": self.state.get("marked")}
            self.cond.notify_all()
        print(f"[{self.state['when']}] {status}{': ' + message if message else ''}", flush=True)

    def run(self, cmd: list[str], what: str):
        env = {**os.environ, "PREPRINT_SITE_ROOT": str(ROOT)}
        res = subprocess.run(self.nice + cmd, cwd=ROOT, env=env, capture_output=True, text=True)
        if res.returncode != 0:
            tail = (res.stderr or res.stdout).strip().splitlines()[-12:]
            raise RuntimeError(f"{what} failed:\n" + "\n".join(tail))
        return res

    def pdf(self) -> None:
        engine = CONFIG.get("pdf_engine", "lualatex")
        self.run(["latexmk", f"-{engine}", f"-outdir={CONFIG['build_dir']}",
                  "-interaction=nonstopmode", "-halt-on-error", CONFIG["main_tex"]], "latexmk")

    def render(self) -> str:
        manuscript = self.out / "manuscript"
        stage = self.out / "stage"
        # The first render in a fresh stage needs htlatex's three passes; later ones
        # reuse the stage's cross-references and need one.
        passes = "1" if (stage / "main.xref").exists() else "3"
        res = self.run([sys.executable, str(TOOLS / "render_manuscript.py"), "--output", str(manuscript),
                        "--stage", str(stage), "--passes", passes], "HTML render")
        return " ".join(l for l in res.stdout.splitlines() if l.startswith("line breaks"))[:200]

    def site(self) -> None:
        new = self.out / "site.new"
        shutil.rmtree(new, ignore_errors=True)
        manuscript = self.out / "manuscript"
        if not (manuscript / "body.html").exists():
            manuscript = SITE / "manuscript"   # site edits before the first render
        self.run([sys.executable, str(TOOLS / "build_site.py"), "--manuscript", str(manuscript),
                  "--output", str(new)], "site build")
        live, old = self.out / "site", self.out / "site.old"
        shutil.rmtree(old, ignore_errors=True)
        if live.exists():
            live.rename(old)
        new.rename(live)
        shutil.rmtree(old, ignore_errors=True)

    def rebuild(self, pdf: bool, render: bool, site: bool = True) -> None:
        with self.lock:
            t0 = time.monotonic()
            try:
                if pdf:
                    self.publish("building", "PDF (latexmk)")
                    self.pdf()
                note = ""
                if render:
                    key = render_inputs_key(self.build_dir, self.main)
                    if key == self.render_key:
                        render, note = False, "manuscript unchanged, render skipped"
                    else:
                        self.publish("building", "HTML from the PDF build")
                        note = self.render()
                        self.render_key = key
                        (self.out / "render-key").write_text(key + "\n")
                if not (render or site or not (self.out / "site").exists()):
                    self.publish("updated", note or "nothing to do")
                    return
                self.publish("building", "site")
                self.site()
                self.last_duration = time.monotonic() - t0
                self.publish("updated", f"{self.last_duration:.0f} s" + (f" — {note}" if note else ""),
                             bump=True)
                if self.baseline:
                    self.marked_wanted.set()
            except Exception as exc:  # noqa: BLE001 - report and keep serving the last good site
                self.publish("error", str(exc))
                if not isinstance(exc, RuntimeError):
                    traceback.print_exc()
            finally:
                self.last_finish, self.last_finish_wall = time.monotonic(), time.time()


def watch_loop(builder: Builder, opts) -> None:
    """Decide when to rebuild: after a unit of work, not after every save.

    A unit of work ends when the PDF build finishes (people: latexmk -pvc on
    save; agents: one PDF build after a batch of edits), or when an agent asks
    with `watch.py --request`. Saves alone rebuild only with --build-pdf, and
    then only after a quiet period. Rules, in order:
      hold     an agent's hold file pauses everything (expires after 10 min)
      lazy     with no preview page open, the preview is only marked out of date
      request  an explicit request builds at once
      settle   otherwise wait until changes stop for --settle seconds,
               but never longer than --max-wait after the first change
      cooldown and leave at least max(--cooldown, 2 x last build) between builds
    """
    out = builder.out
    pdf_files = [builder.build_dir / f"{builder.main}.pdf"]
    seen_pdf = snapshot(pdf_files)
    seen_src = snapshot(tex_sources())
    seen_site = snapshot(site_inputs())
    seen_req = snapshot([request_file(out)])
    pending = {"pdf": False, "render": False, "site": False}
    first_change = last_change = 0.0
    while True:
        time.sleep(opts.interval)
        now = time.monotonic()
        now_pdf, now_src, now_site = snapshot(pdf_files), snapshot(tex_sources()), snapshot(site_inputs())
        now_req = snapshot([request_file(out)])
        changed = False
        if now_pdf != seen_pdf and all(now_pdf.values()):
            pending["render"] = pending["site"] = changed = True
        if now_src != seen_src and builder.build_pdf:
            pending["pdf"] = pending["render"] = pending["site"] = changed = True
        if now_site != seen_site:
            pending["site"] = changed = True
        if now_req != seen_req and all(now_req.values()):
            builder.requested.set()
        seen_pdf, seen_src, seen_site, seen_req = now_pdf, now_src, now_site, now_req
        if changed:
            first_change = first_change or now
            last_change = now
        requested = builder.requested.is_set()
        if requested:
            pending["render"] = pending["site"] = True
        if not any(pending.values()):
            continue

        if hold_active(out):
            builder.publish("held", "an agent is mid-edit (hold file); rebuild when it is released")
            continue
        if builder.clients == 0 and not opts.eager:
            builder.publish("stale", "out of date; rebuilds when a preview page is open")
            continue
        if not requested:
            quiet = now - last_change >= opts.settle
            overdue = first_change and now - first_change >= opts.max_wait
            if not (quiet or overdue):
                builder.publish("waiting", "changes still arriving")
                continue
            cooldown = max(opts.cooldown, min(2 * builder.last_duration, opts.max_wait / 2))
            left = cooldown - (now - builder.last_finish)
            if builder.last_finish and left > 0:
                at = dt.datetime.fromtimestamp(round(builder.last_finish_wall + cooldown)).strftime("%H:%M:%S")
                builder.publish("waiting", f"cooldown, next rebuild at {at}")
                continue

        job = dict(pending)
        pending = {k: False for k in pending}
        first_change = 0.0
        builder.requested.clear()
        builder.rebuild(pdf=job["pdf"], render=job["render"], site=job["site"])
        seen_pdf = snapshot(pdf_files)    # our own latexmk run is not a new change
        seen_src = snapshot(tex_sources())


# ---------------------------------------------------------------- asking

WORD = re.compile(r"(?<!\\)\b[A-Za-z][A-Za-z'’]+")


def source_words() -> list[tuple[str, str, int]]:
    words = []
    for path in tex_sources():
        if path.suffix != ".tex" or not path.exists():
            continue
        rel = path.relative_to(ROOT).as_posix()
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            code = line.split("%")[0] if not line.lstrip().startswith("%") else ""
            for m in WORD.finditer(code):
                words.append((m.group(0).lower(), rel, n))
    return words


def locate(text: str) -> dict | None:
    """Find the selected passage in the TeX sources by its longest run of matching words."""
    plain = re.sub(r"\\\(.*?\\\)|\\\[.*?\\\]", " ", text, flags=re.S)
    want = [w.lower() for w in WORD.findall(plain)]
    if len(want) < 2:
        return None
    have = source_words()
    keys = [w for w, _, _ in have]
    sm = difflib.SequenceMatcher(None, keys, want, autojunk=False)
    m = sm.find_longest_match(0, len(keys), 0, len(want))
    if m.size < min(3, len(want)):
        return None
    first, last = have[m.a], have[m.a + m.size - 1]
    lines = [first[2], last[2]] if first[1] == last[1] else [first[2], first[2]]
    return {"file": first[1], "lines": lines, "matched_words": m.size, "selected_words": len(want)}


LABEL = re.compile(r"\\label\s*\{([^}]+)\}")


def locate_label(label: str) -> dict | None:
    """The source line of \\label{label} (an equation, figure or section the reader clicked)."""
    for path in tex_sources():
        if path.suffix != ".tex" or not path.exists():
            continue
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            code = line.split("%")[0] if not line.lstrip().startswith("%") else ""
            if any(m.group(1).strip() == label for m in LABEL.finditer(code)):
                return {"file": path.relative_to(ROOT).as_posix(), "line": n, "end_line": n, "by": "label"}
    return None


def locate_word(before: str, word: str, after: str) -> dict | None:
    """The source line of one clicked word, placed by the words around it.

    The clicked word alone is ambiguous, so the words before and after it are matched as
    one run against the TeX sources (as `locate` does for a selection) and the line of
    the clicked word within that run is returned. A click outside the matched run falls
    back to the run's nearest end."""
    def words(t: str) -> list[str]:
        plain = re.sub(r"\\\(.*?\\\)|\\\[.*?\\\]", " ", t, flags=re.S)
        return [w.lower() for w in WORD.findall(plain)]
    pre, here, post = words(before)[-12:], words(word)[:1], words(after)[:12]
    if not here:
        return None
    want = pre + here + post
    k = len(pre)
    have = source_words()
    keys = [w for w, _, _ in have]
    sm = difflib.SequenceMatcher(None, keys, want, autojunk=False)
    m = sm.find_longest_match(0, len(keys), 0, len(want))
    if m.size < min(3, len(want)):
        return None
    i = m.a + min(max(k - m.b, 0), m.size - 1)
    _, rel, n = have[i]
    return {"file": rel, "line": n, "end_line": n, "by": "words",
            "exact": m.b <= k < m.b + m.size, "matched_words": m.size}


def open_request_file(out: Path) -> Path:
    """Where a Ctrl-click asks the OpenCode desktop plugin (tex-source-open) to open a source file."""
    return out / "open-request.json"


def open_editor() -> str:
    """The terminal editor a Ctrl-click opens: PREVIEW_EDITOR, VISUAL or EDITOR in the watcher's
    environment, else nvim, vim or vi from PATH, by absolute path (the terminal's shell
    may have a shorter PATH than the watcher)."""
    for var in ("PREVIEW_EDITOR", "VISUAL", "EDITOR"):
        if os.environ.get(var, "").strip():
            return os.environ[var].strip()
    found = next((shutil.which(e) for e in ("nvim", "vim") if shutil.which(e)), None)
    return shlex.quote(found) if found else "vi"



def open_argv(file: str, line: int) -> list[str]:
    """The editor's argument vector, run as a session terminal's program (no shell, so login
    shells that start tmux or print banners cannot intercept it): program by absolute path."""
    argv = shlex.split(open_editor()) or ["vi"]
    argv[0] = shutil.which(argv[0]) or argv[0]
    return argv + [f"+{int(line)}", file]


def open_command(file: str, line: int) -> str:
    """open_argv as one shell line, for display and logs."""
    return " ".join(shlex.quote(a) for a in open_argv(file, line))


def located_request(payload: dict) -> dict:
    """An open request for a Ctrl-clicked word or label, with its source line when found."""
    label = str(payload.get("label", ""))[:200]
    loc = locate_label(label) if label else None
    if loc is None:
        loc = locate_word(str(payload.get("before", ""))[:2000], str(payload.get("word", ""))[:200],
                          str(payload.get("after", ""))[:2000])
    req = {"id": uuid.uuid4().hex[:8], "time": dt.datetime.now().isoformat(timespec="seconds"),
           "epoch_ms": int(time.time() * 1000), "located": loc is not None}
    return {**req, **(loc or {})}


def open_direct(desktop: desktop_direct.DirectDesktop, payload: dict) -> dict:
    """Locate a Ctrl-click and open it on the desktop over SSH; posts nothing for the plugin."""
    req = located_request(payload)
    if req["located"]:
        try:
            desktop.open(req["file"], req["line"], shlex.split(open_editor()))
            req["opened"] = True
        except (desktop_direct.DesktopError, ValueError, OSError) as exc:
            req.update(opened=False, error=str(exc))
    return req


def record_open(out: Path, payload: dict) -> dict:
    """Locate a Ctrl-clicked word or label in the TeX sources and post an open request.

    PREVIEW_OPEN_IN chooses where the desktop plugin opens it: "terminal" (default; the
    editor of open_editor in a new terminal of the session) or "panel" (the app's file view)."""
    req = located_request(payload)
    if req["located"]:
        where = os.environ.get("PREVIEW_OPEN_IN", "terminal").strip().lower()
        req["open_in"] = "panel" if where == "panel" else "terminal"
        if req["open_in"] == "terminal":
            req["argv"] = open_argv(req["file"], req["line"])
            req["command"] = open_command(req["file"], req["line"])
        out.mkdir(parents=True, exist_ok=True)
        tmp = open_request_file(out).with_suffix(".tmp")
        tmp.write_text(json.dumps(req) + "\n")
        tmp.replace(open_request_file(out))    # atomic: the plugin never reads half a request
    return req


DICTATE_ACTIONS = ("start", "stop", "cancel")


def dictate_request_file(out: Path) -> Path:
    """Where the Ask box's microphone asks the OpenCode desktop plugin (hex-dictate) to drive Hex."""
    return out / "dictate-request.json"


def dictate_state_file(out: Path) -> Path:
    """Where the hex-dictate plugin reports the last request's state (listening, done with text, ...)."""
    return out / "dictate-state.json"


def record_dictate(out: Path, payload: dict) -> dict:
    """Post a Hex dictation request (start, stop or cancel) for the desktop plugin."""
    action = str(payload.get("action", ""))
    if action not in DICTATE_ACTIONS:
        return {"error": f"unknown action {action!r}"}
    req = {"id": uuid.uuid4().hex[:8], "action": action, "epoch_ms": int(time.time() * 1000)}
    out.mkdir(parents=True, exist_ok=True)
    tmp = dictate_request_file(out).with_suffix(".tmp")
    tmp.write_text(json.dumps(req) + "\n")
    tmp.replace(dictate_request_file(out))    # atomic: the plugin never reads half a request
    return req


def dictate_state(out: Path) -> dict:
    try:
        state = json.loads(dictate_state_file(out).read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def make_prompt(q: dict) -> str:
    where = []
    if q.get("source"):
        s = q["source"]
        span = f"{s['lines'][0]}" if s["lines"][0] == s["lines"][1] else f"{s['lines'][0]}-{s['lines'][1]}"
        where.append(f"{s['file']}:{span}")
    if q.get("section"):
        where.append(f"section \"{q['section']}\"")
    if q.get("equation"):
        where.append(f"after equation {q['equation']}")
    if q.get("page"):
        where.append(f"preview page {q['page']}" + (f"#{q['anchor']}" if q.get("anchor") else ""))
    head = "About this passage of the manuscript" + (f" ({', '.join(where)})" if where else "")
    quoted = "\n".join("> " + l for l in q["text"].strip().splitlines())
    ask = q.get("question", "").strip() or "Explain this passage."
    tex = ""
    if q.get("source"):
        tex = f"\nTeX source ({q['source']['file']}):\n```tex\n{tex_excerpt(q['source'])}\n```\n"
    return f"{head}:\n\n{quoted}\n{tex}\n{ask}\n"


def tex_excerpt(source: dict, limit: int = 40) -> str:
    """The TeX lines of the located passage (at most `limit`)."""
    try:
        lines = (ROOT / source["file"]).read_text(errors="replace").splitlines()
    except OSError:
        return ""
    a, b = source["lines"]
    return "\n".join(lines[a - 1:min(b, a + limit - 1)])


def record_question(out: Path, payload: dict) -> dict:
    q = {
        "id": uuid.uuid4().hex[:8],
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "status": "new",
        "target": ask_router.current_target(ROOT),      # fixed here: never sent to both
        "text": str(payload.get("text", ""))[:4000],
        "question": str(payload.get("question", ""))[:2000],
        "section": str(payload.get("section", ""))[:200],
        "equation": str(payload.get("equation", ""))[:200],
        "page": str(payload.get("page", ""))[:200],
        "anchor": str(payload.get("anchor", ""))[:200],
        # The view it was asked from; the source is always located in the clean sources.
        "view": "marked" if payload.get("view") == "marked" else "clean",
    }
    shown = payload.get("session")          # the chat the Ask box named; checked again before sending
    if q["target"] == "openclaw" and isinstance(shown, str) and shown:
        q["shown"] = shown[:300]
    q["source"] = locate(q["text"])
    q["prompt"] = make_prompt(q)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "questions.jsonl").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)      # ask_inbox.py rewrites the file under the same lock
        fh.write(json.dumps(q) + "\n")
    return q


def deliver(qid: str) -> dict:
    """Queue question `qid` (and any earlier undelivered one) in its target; never raises."""
    try:
        for r in ask_router.deliver_pending(ROOT):
            if r["id"] == qid:
                return r
        for line in ask_router.inbox(ROOT).read_text().splitlines():     # sent by a simultaneous Ask
            q = json.loads(line) if line.strip() else {}
            if q.get("id") == qid and q.get("message"):
                return {"id": qid, "delivered": True, "session": q["session"], "message": q["message"],
                        "title": (q.get("openclaw") or {}).get("title", "")}
        return {"delivered": False, "error": "question not found in the inbox"}
    except Exception as exc:  # noqa: BLE001 - the preview keeps serving; the question stays queued
        return {"delivered": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- serving

def refuse(headers) -> str:
    """Why a request may not reach the desktop or an OpenClaw chat; empty when it may."""
    origins = {desktop_direct.clean_origin(o) for o in desktop_direct.names(os.environ.get("PREVIEW_ALLOW_ORIGINS", ""))}
    bound = ask_router.route(ROOT).get("origin")
    return desktop_direct.same_site(headers, desktop_direct.names(os.environ.get("PREVIEW_ALLOW_HOSTS", "")),
                                    origins | ({bound} if bound else set()))


def make_handler(builder: Builder, out: Path, desktop: desktop_direct.DirectDesktop | None = None):
    inject = INJECT.replace("<script ", '<script data-desktop="direct" ') if desktop else INJECT

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(out / "site"), **kw)

        def log_message(self, fmt, *args):  # quiet
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/__events":
                return self.events()
            if path.startswith("/__preview/"):
                f = PREVIEW_ASSETS / Path(path).name
                return self.file(f) if f.is_file() else self.send_error(404)
            if path == "/__marked.pdf":
                f = out / "marked" / "manuscript" / "diff.pdf"
                if not f.is_file():
                    return self.send_error(404, "no marked PDF yet")
                data = f.read_bytes()
                return self.send_bytes(data, "application/pdf")
            if path == "/__review/annotations.json":
                f = out / "marked" / "annotations.json"
                return self.file(f) if f.is_file() and builder.baseline else self.json({})
            if path == "/__review/letter":
                f = builder.letter()
                if not f:
                    return self.send_error(404, "no response letter configured")
                return self.send_bytes(f.read_bytes(), self.guess_type(str(f)))
            if path == "/marked" or path.startswith("/marked/"):
                return self.marked(path[len("/marked"):] or "/")
            if path == "/__dictate":
                if desktop:
                    refused = refuse(self.headers)
                    return self.json({"error": refused}, 403) if refused else self.json(desktop.state())
                return self.json(dictate_state(out))
            if path == "/__target":
                refused = refuse(self.headers)
                return self.json({"error": refused}, 403) if refused else self.json(ask_router.describe_target(ROOT))
            if path == "/__state":
                return self.json({**builder.state, "root": str(ROOT), "baseline": builder.baseline,
                                  "routes": True, "follow": True,     # start_preview.py: what this server reads in route.json
                                  **({"desktop": "direct"} if desktop else {})})
            if not (out / "site").exists():
                page = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Preview</title></head>"
                        "<body style='font:15px system-ui;margin:3em'><p>Building the first preview "
                        "from the PDF build; this page reloads when it is ready.</p></body></html>")
                return self.send_bytes(page.replace("</body>", inject + "</body>").encode(),
                                       "text/html; charset=utf-8")
            target = Path(self.translate_path(path))
            if target.is_dir():
                target = target / "index.html"
            if target.suffix == ".html" and target.is_file():
                html = target.read_text(errors="replace")
                html = html.replace("</body>", inject + "</body>", 1) if "</body>" in html else html + inject
                return self.send_bytes(html.encode(), "text/html; charset=utf-8")
            return super().do_GET()

        def marked(self, rest: str):
            site = (out / "marked-site").resolve()
            if not site.exists():
                msg = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Marked view</title></head>"
                       "<body style='font:15px system-ui;margin:3em'><p>The marked view is being built "
                       "(or no baseline is set); this page reloads when it is ready.</p></body></html>")
                return self.send_bytes(msg.replace("</body>", inject + "</body>").encode(),
                                       "text/html; charset=utf-8")
            if rest.endswith("/"):
                rest += "index.html"
            target = (site / rest.lstrip("/")).resolve()
            if not target.is_relative_to(site) or not target.is_file():
                return self.send_error(404)
            if target.suffix == ".html":
                html = target.read_text(errors="replace")
                html = html.replace("</body>", inject + "</body>", 1) if "</body>" in html else html + inject
                return self.send_bytes(html.encode(), "text/html; charset=utf-8")
            ctype = self.guess_type(str(target))
            return self.send_bytes(target.read_bytes(), ctype)

        def do_POST(self):
            if self.path == "/__rebuild":
                builder.requested.set()
                return self.json({"queued": True})
            if self.path not in ("/__ask", "/__open", "/__dictate"):
                return self.send_error(404)
            size = int(self.headers.get("Content-Length", 0))
            if size > 64_000:
                return self.send_error(413)
            body = self.rfile.read(size)
            # An OpenClaw question starts an agent turn, so another web page must not send one either.
            guarded = ask_router.current_target(ROOT) == "openclaw" if self.path == "/__ask" else bool(desktop)
            if guarded:
                refused = refuse(self.headers)
                if not refused and self.headers.get_content_type() != "application/json":
                    refused = "not a JSON request"        # a form post needs no permission across sites
                if refused:
                    return self.json({"error": refused}, 403)
            try:
                payload = json.loads(body or b"{}")
            except json.JSONDecodeError:
                return self.send_error(400)
            if not isinstance(payload, dict):
                return self.send_error(400)
            if self.path == "/__dictate":
                return self.json(desktop.dictate(payload) if desktop else record_dictate(out, payload))
            if self.path == "/__open":
                req = open_direct(desktop, payload) if desktop else record_open(out, payload)
                if req["located"]:
                    print(f"[{req['time'][11:]}] open {req['file']}:{req['line']}"
                          + (f" failed: {req['error']}" if req.get("error") else ""), flush=True)
                return self.json(req)
            q = record_question(out, payload)
            q["delivery"] = deliver(q["id"])
            where = f" ({q['source']['file']}:{q['source']['lines'][0]})" if q["source"] else ""
            d = q["delivery"]
            print(f"[{q['time'][11:]}] question {q['id']}{where} "
                  + (f"queued in {ask_router.TARGETS[q['target']]} session {d['session']}" if d.get("delivered")
                     else f"kept in the inbox: {d.get('error')}"), flush=True)
            return self.json(q)

        def file(self, f: Path):
            ctype = {".js": "text/javascript", ".css": "text/css", ".json": "application/json"}.get(f.suffix, "application/octet-stream")
            return self.send_bytes(f.read_bytes(), ctype + "; charset=utf-8")

        def json(self, obj, status: int = 200):
            return self.send_bytes(json.dumps(obj).encode(), "application/json", status)

        def send_bytes(self, data: bytes, ctype: str, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            last = None
            with builder.cond:
                builder.clients += 1
                builder.last_client = time.monotonic()
            try:
                while True:
                    with builder.cond:
                        if builder.state == last:
                            builder.cond.wait(timeout=15)
                        state = dict(builder.state)
                    if state == last:
                        self.wfile.write(b": keep-alive\n\n")
                    else:
                        self.wfile.write(f"data: {json.dumps(state)}\n\n".encode())
                        last = state
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            finally:
                with builder.cond:
                    builder.clients -= 1
                    builder.last_client = time.monotonic()

    return Handler


def idle_exit(builder: Builder, server, minutes: float) -> None:
    """Stop the server once no preview page has been open for `minutes`.

    Every open page (any browser, including OpenCode's) holds a /__events
    stream, so `builder.clients` counts open tabs; a closed tab or a closed
    desktop app drops its stream within one keep-alive (15 s). The grace
    period covers reloads, Clean/Marked switches and closing the app briefly;
    the clock also starts at launch, before the first tab opens. A running
    build is allowed to finish first.
    """
    limit = minutes * 60
    step = min(30.0, max(limit / 4, 0.25))
    while True:
        time.sleep(step)
        with builder.cond:
            idle = builder.clients == 0 and time.monotonic() - builder.last_client >= limit
        if idle and not builder.lock.locked() and not builder.marked_lock.locked():
            print(f"no preview page open for {minutes:g} min: stopping "
                  f"({dt.datetime.now().isoformat(timespec='seconds')})", flush=True)
            server.shutdown()
            return


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1", help="interface to serve on (default local only)")
    ap.add_argument("--dir", default=str(default_dir()), help="preview working directory")
    ap.add_argument("--build-pdf", action="store_true",
                    help="run latexmk when a source file is saved (otherwise wait for the editor's build)")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between checks")
    ap.add_argument("--settle", type=float, default=1.5, help="quiet seconds before rebuilding")
    ap.add_argument("--max-wait", type=float, default=120,
                    help="rebuild at the latest this many seconds after the first change, even if "
                         "changes keep arriving (default 120)")
    ap.add_argument("--cooldown", type=float, default=10,
                    help="least seconds between rebuilds; the watcher uses twice the last build's "
                         "duration when that is longer, up to half of --max-wait (default 10)")
    ap.add_argument("--eager", action="store_true",
                    help="rebuild even when no preview page is open")
    ap.add_argument("--idle-exit", type=float, default=15, metavar="MIN",
                    help="stop the server after this many minutes with no preview page open in any "
                         "browser (default 15; 0 keeps it running)")
    ap.add_argument("--baseline", default=None,
                    help="Git ref (commit or tag) to mark changes against: adds the Marked view "
                         "(default research-project.yml review.baseline; '' turns it off)")
    ap.add_argument("--annotations", default=None,
                    help="private sidecar explaining the marked changes (default research-project.yml "
                         "review.annotations, which must be under .agent-runtime/)")
    ap.add_argument("--once", action="store_true", help="build the preview once and exit (no server)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--request", action="store_true",
                      help="ask a running watcher to rebuild now (end of a unit of work), then exit")
    mode.add_argument("--hold", action="store_true",
                      help="pause rebuilds while a multi-file edit is in progress, then exit "
                           f"(expires after {HOLD_EXPIRY // 60} min; renew by running it again)")
    mode.add_argument("--release", action="store_true",
                      help="end a --hold and rebuild if anything changed, then exit")
    args = ap.parse_args()

    out = Path(args.dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.hold:
        hold_file(out).write_text(dt.datetime.now().isoformat(timespec="seconds") + "\n")
        print(f"preview rebuilds paused ({hold_file(out)}); run --release when the edit is done")
        return 0
    if args.release or args.request:
        hold_file(out).unlink(missing_ok=True)
        request_file(out).write_text(dt.datetime.now().isoformat(timespec="seconds") + "\n")
        print("preview rebuild requested" + (" and hold released" if args.release else ""))
        return 0
    try:
        desktop = None if args.once else desktop_direct.from_environment(ROOT)
        questions = ask_router.TARGETS[ask_router.current_target(ROOT)]
        ask_router.target_from_environment()      # a typo stops the start even with a bound chat
        refuse({})                                # so does a malformed PREVIEW_ALLOW_ORIGINS
    except ValueError as exc:
        print(f"preview: {exc}", file=sys.stderr)
        return 2
    builder = Builder(out, args.build_pdf)
    builder.baseline = review_baseline(args.baseline)
    builder.annotations = review_annotations(args.annotations) if builder.baseline else None
    if builder.baseline:
        print(f"marked view: changes since {builder.baseline}", flush=True)
    pdf = builder.build_dir / f"{builder.main}.pdf"
    if not pdf.exists() and not args.build_pdf:
        print(f"no {pdf.relative_to(ROOT)} yet: build the PDF (or pass --build-pdf)", file=sys.stderr)
    if args.once:
        builder.rebuild(pdf=args.build_pdf and not pdf.exists(), render=pdf.exists() or args.build_pdf)
        if builder.baseline and builder.state["status"] == "updated":
            builder.rebuild_marked()
            if (builder.state.get("marked") or {}).get("status") != "updated":
                return 1
        return 0 if builder.state["status"] == "updated" else 1
    threading.Thread(target=builder.rebuild, daemon=True,
                     kwargs={"pdf": args.build_pdf and not pdf.exists(),
                             "render": pdf.exists() or args.build_pdf}).start()

    if builder.baseline:
        threading.Thread(target=builder.marked_loop, daemon=True).start()
        if (out / "marked-site").exists():
            builder.marked_state(status="updated", version=0, **(json.loads(
                (out / "marked" / "review.json").read_text()) if (out / "marked" / "review.json").exists() else {}))
    hold_file(out).unlink(missing_ok=True)        # a hold from an earlier session is stale
    threading.Thread(target=watch_loop, args=(builder, args), daemon=True).start()
    server = None
    for port in range(args.port, args.port + 20):     # the next free port if this one is taken
        try:
            server = http.server.ThreadingHTTPServer((args.host, port), make_handler(builder, out, desktop))
            break
        except OSError:
            continue
    if server is None:
        print(f"no free port in {args.port}-{args.port + 19}", file=sys.stderr)
        return 1
    server.daemon_threads = True
    url = f"http://{args.host}:{port}/"
    (out / "url").write_text(url + "\n")
    print(f"preview: {url}\n  open it in any browser (remote: ssh -L {port}:127.0.0.1:{port} <host>)\n"
          f"  questions go to the project's {questions} session; queue: {out / 'questions.jsonl'}", flush=True)
    if desktop:
        print(f"  dictation and Ctrl-click: direct, on {desktop.host} over ssh", flush=True)
    if args.idle_exit > 0:
        print(f"  stops after {args.idle_exit:g} min with no preview page open (--idle-exit)", flush=True)
        threading.Thread(target=idle_exit, args=(builder, server, args.idle_exit), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:                                    # leave no address behind that answers nothing
            if (out / "url").read_text().strip() == url:
                (out / "url").unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
