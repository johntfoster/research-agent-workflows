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
