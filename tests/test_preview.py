"""Tests for the live preview (watch.py) and its question inbox (ask_inbox.py); no TeX needed."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
import urllib.request

import test_preprint_site as base

TOOLS = base.TOOLS


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PreviewTests(unittest.TestCase):
    def setUp(self):
        # Reuse the site fixture paper; give its section some prose to locate.
        self.fixture = base.PreprintSiteTests(methodName="setUp")
        self.fixture.setUp()
        self.root = self.fixture.root
        (self.root / "sec.tex").write_text(
            "% a comment that mentions the stored elastic energy\n"
            "The stored elastic energy of the spring is quadratic\n"
            "in the stretch $x$, with stiffness $k$ fixed by the material.\n"
            "\\begin{equation} W \\label{eq:energy} \\end{equation}\n")
        self.env = {**os.environ, "PREPRINT_SITE_ROOT": str(self.root)}
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.terminate()
            p.wait(timeout=10)
        self.fixture.tearDown()

    def py(self, code: str) -> str:
        res = subprocess.run([sys.executable, "-c", code], cwd=self.root, env=self.env,
                             capture_output=True, text=True, check=True)
        return res.stdout

    def inbox(self, *args, stdin="") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "ask_inbox.py"), *args], cwd=self.root,
                              env=self.env, input=stdin, capture_output=True, text=True)

    def test_locate_finds_the_source_lines_of_a_selection(self):
        out = self.py(
            f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import watch, json;"
            "q = watch.record_question(watch.ROOT / '.agent-runtime' / 'preview', {"
            "'text': 'The stored elastic energy of the spring is quadratic in the stretch \\\\(x\\\\), with stiffness',"
            "'question': 'Why quadratic?', 'equation': '(1) eq:energy'});"
            "print(json.dumps(q))")
        q = json.loads(out)
        self.assertEqual(q["source"]["file"], "sec.tex")
        self.assertEqual(q["source"]["lines"], [2, 3])     # the comment line is not matched
        self.assertIn("sec.tex:2-3", q["prompt"])
        self.assertIn("after equation (1) eq:energy", q["prompt"])
        self.assertIn("> The stored elastic energy", q["prompt"])
        self.assertTrue(q["prompt"].rstrip().endswith("Why quadratic?"))
        rows = (self.root / ".agent-runtime" / "preview" / "questions.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(rows[0])["status"], "new")

    def write_inbox(self, *rows):
        d = self.root / ".agent-runtime" / "preview"
        d.mkdir(parents=True, exist_ok=True)
        (d / "questions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return d / "questions.jsonl"

    def test_inbox_peek_take_and_hook(self):
        row = {"id": "a1", "time": "2026-01-01T00:00:00", "status": "new", "prompt": "About sec.tex:2:\n\n> x\n\nWhy?\n"}
        path = self.write_inbox(row, {**row, "id": "b2", "status": "delivered"})
        peek = self.inbox("--peek").stdout
        self.assertIn("preview question a1", peek)
        self.assertNotIn("b2", peek)
        self.assertIn('"status": "new"', path.read_text())          # peek leaves it new
        self.assertIn("preview question a1", self.inbox().stdout)
        self.assertNotIn('"status": "new"', path.read_text())      # now delivered
        self.assertIn("no new questions", self.inbox().stdout)
        self.assertIn("b2", self.inbox("--all").stdout)
        # Hook: only under Claude Code (Copilot also reads .claude/settings.json).
        self.write_inbox({**row, "id": "z9"})
        self.env["ASK_HOOK_HARNESS"] = "copilot"
        self.assertEqual(self.inbox("--hook", stdin="{}").stdout, "")
        self.assertIn('"status": "new"', path.read_text())          # left for a Claude session
        self.env["ASK_HOOK_HARNESS"] = "claude"
        self.assertIn("preview question z9", self.inbox("--hook", stdin="{}").stdout)
        # Hook: nothing to add gives no output; a new question becomes additionalContext.
        self.assertEqual(self.inbox("--hook", stdin="{}").stdout, "")
        self.write_inbox({**row, "id": "c3"})
        hook = json.loads(self.inbox("--hook", stdin='{"prompt": "hi"}').stdout)
        ctx = hook["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(hook["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("preview question c3", ctx)
        self.assertEqual(self.inbox("--hook", stdin="{}").stdout, "")
        # A damaged inbox never blocks the user's message.
        path.write_text("{not json\n")
        res = self.inbox("--hook", stdin="{}")
        self.assertEqual((res.returncode, res.stdout), (0, ""))

    def router(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "ask_router.py"), *args], cwd=self.root,
                              env=self.env, capture_output=True, text=True)

    def test_router_gives_each_question_to_the_most_recent_receiver(self):
        a = subprocess.Popen(["sleep", "60"]); b = subprocess.Popen(["sleep", "60"])
        self.procs += [a, b]
        row = {"id": "q1", "time": "2026-01-01T00:00:00", "status": "new", "prompt": "Why?\n"}
        path = self.write_inbox(row)
        self.assertEqual(self.router("--register", "A", "--pid", str(a.pid), "--active").returncode, 0)
        time.sleep(0.05)
        self.router("--register", "B", "--pid", str(b.pid), "--active")
        self.assertEqual(json.loads(self.router("--claim-for", "A").stdout), [])       # not the target
        self.assertIn('"status": "new"', path.read_text())
        self.assertEqual([r["id"] for r in json.loads(self.router("--claim-for", "B").stdout)], ["q1"])
        self.assertIn('"delivered_to": "B"', path.read_text())
        self.router("--requeue", "q1")                                                  # a failed delivery
        self.assertIn('"status": "new"', path.read_text())
        self.router("--register", "B", "--pid", str(b.pid), "--idle")                   # B steps aside
        self.assertEqual([r["id"] for r in json.loads(self.router("--claim-for", "A").stdout)], ["q1"])
        self.write_inbox({**row, "id": "q2"})
        self.router("--register", "B", "--pid", str(b.pid), "--active")
        b.terminate(); b.wait()                                                         # B's process ends
        self.assertEqual([r["id"] for r in json.loads(self.router("--claim-for", "A").stdout)], ["q2"])
        status = self.router("--status").stdout
        self.assertIn("* A", status)

    def test_start_preview_starts_once_reports_and_stops(self):
        port = free_port()
        start = [sys.executable, str(TOOLS / "start_preview.py")]
        run = lambda *a: subprocess.run([*start, *a], cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(run("--status").returncode, 1)
        first = run("--json", "--", "--port", str(port))
        self.assertEqual(first.returncode, 0, first.stderr)
        state = json.loads(first.stdout)
        self.assertTrue(state["started"])
        self.assertEqual(state["url"], f"http://127.0.0.1:{port}/")
        try:
            again = json.loads(run("--json").stdout)                 # reused, not a second watcher
            self.assertEqual((again["started"], again["url"]), (False, state["url"]))
            live = json.load(urllib.request.urlopen(state["url"] + "__state", timeout=5))
            self.assertEqual(Path(live["root"]).resolve(), self.root.resolve())
            self.assertEqual(run("--status").returncode, 0)
        finally:
            self.assertEqual(run("--stop").returncode, 0)
        self.assertEqual(run("--status").returncode, 1)

    def test_vscode_extension_package(self):
        sys.path.insert(0, str(TOOLS))
        import install_vscode_extension as inst
        out = Path(self.root) / "vsix"
        vsix = inst.package(out)
        import zipfile
        with zipfile.ZipFile(vsix) as z:
            m = json.loads(z.read("extension/package.json"))
            self.assertEqual(m["version"], inst.version())
            self.assertIn("ask_router.py", " ".join(m["activationEvents"]))
            self.assertIn('Version="%s"' % inst.version(), z.read("extension.vsixmanifest").decode())
        node = __import__("shutil").which("node")
        if node:
            res = subprocess.run([node, "--check", str(TOOLS / "vscode" / "extension.js")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_hold_expiry_and_request_files(self):
        w = [sys.executable, str(TOOLS / "watch.py")]
        d = self.root / ".agent-runtime" / "preview"
        subprocess.run(w + ["--hold"], cwd=self.root, env=self.env, check=True, capture_output=True)
        code = (f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import watch;"
                f"print(watch.hold_active(watch.Path({str(d)!r})))")
        self.assertEqual(self.py(code).strip(), "True")
        old = time.time() - 3600
        os.utime(d / "hold", (old, old))
        self.assertEqual(self.py(code).strip(), "False")              # a forgotten hold expires
        subprocess.run(w + ["--release"], cwd=self.root, env=self.env, check=True, capture_output=True)
        self.assertFalse((d / "hold").exists())
        self.assertTrue((d / "rebuild-request").exists())

    def test_server_injects_preview_and_queues_questions(self):
        port = free_port()
        out = self.root / ".agent-runtime" / "preview"
        p = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), "--port", str(port)],
                             cwd=self.root, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        url = f"http://127.0.0.1:{port}"
        state = {}
        for _ in range(100):           # no PDF in the fixture: the first build is the site only
            try:
                state = json.load(urllib.request.urlopen(url + "/__state", timeout=2))
                if state["status"] in ("updated", "error"):
                    break
            except OSError:
                pass
            time.sleep(0.2)
        self.assertEqual(state.get("status"), "updated", state)
        self.assertEqual((out / "url").read_text().strip(), url + "/")
        html = urllib.request.urlopen(url + "/", timeout=5).read().decode()
        self.assertIn("/__preview/preview.js", html)
        self.assertIn("/__preview/preview.js", html[html.rindex("<script"):])   # injected at the end
        js = urllib.request.urlopen(url + "/__preview/preview.js", timeout=5)
        self.assertIn("javascript", js.headers["Content-Type"])
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(url + "/__preview/watch.py", timeout=5)
        req = urllib.request.Request(url + "/__ask", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"text": "stored elastic energy of the spring is quadratic",
                                                      "question": "Why?"}).encode())
        q = json.load(urllib.request.urlopen(req, timeout=5))
        self.assertEqual(q["source"], {"file": "sec.tex", "lines": [2, 2], "matched_words": 8, "selected_words": 8})
        self.assertIn(q["id"], (out / "questions.jsonl").read_text())
        req = urllib.request.Request(url + "/__rebuild", method="POST", data=b"")
        self.assertTrue(json.load(urllib.request.urlopen(req, timeout=5))["queued"])


if __name__ == "__main__":
    unittest.main()
