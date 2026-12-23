"""Tests for the live preview (watch.py), its inbox (ask_inbox.py) and Ask -> OpenCode (ask_router.py); no TeX needed."""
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
from opencode_stub import StubOpenCode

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
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("OPENCODE_")}
        self.env["PREPRINT_SITE_ROOT"] = str(self.root)
        # Never reach a real OpenCode server from the tests.
        self.env["OPENCODE_SERVER_URL"] = "http://127.0.0.1:9"
        self.env["OPENCODE_SERVER_PASSWORD"] = "unused"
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
        self.assertIn("```tex\nThe stored elastic energy of the spring is quadratic\nin the stretch $x$", q["prompt"])
        rows = (self.root / ".agent-runtime" / "preview" / "questions.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(rows[0])["status"], "new")

    def test_ctrl_click_locates_the_word_or_label_and_writes_an_open_request(self):
        self.env["PREVIEW_EDITOR"] = "myed"
        out = self.py(
            f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import watch, json;"
            "d = watch.ROOT / '.agent-runtime' / 'preview';"
            "a = watch.record_open(d, {'before': 'is quadratic in the', 'word': 'stretch', 'after': ', with stiffness k fixed'});"
            "b = watch.record_open(d, {'before': 'The stored elastic', 'word': 'energy', 'after': 'of the spring is'});"
            "c = watch.record_open(d, {'label': 'eq:energy', 'word': 'ignored'});"
            "e = watch.record_open(d, {'before': 'nothing like', 'word': 'this', 'after': 'appears anywhere here'});"
            "print(json.dumps([a, b, c, e, json.loads(watch.open_request_file(d).read_text())]))")
        a, b, c, e, written = json.loads(out)
        self.assertEqual((a["file"], a["line"], a["exact"]), ("sec.tex", 3, True))   # the clicked word's own line
        self.assertEqual((a["open_in"], a["argv"], a["command"]), ("terminal", ["myed", "+3", "sec.tex"], "myed +3 sec.tex"))
        self.assertEqual((b["file"], b["line"]), ("sec.tex", 2))                     # not the comment on line 1
        self.assertEqual((c["file"], c["line"], c["by"]), ("sec.tex", 4, "label"))
        self.assertFalse(e["located"])
        self.assertEqual(written["id"], c["id"])          # an unlocated click leaves the last request alone
        self.assertNotIn("tex-source-open", json.dumps(written))

    def write_inbox(self, *rows):
        d = self.root / ".agent-runtime" / "preview"
        d.mkdir(parents=True, exist_ok=True)
        (d / "questions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return d / "questions.jsonl"

    def test_inbox_peek_take_and_all(self):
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

    def router(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "ask_router.py"), *args], cwd=self.root,
                              env=self.env, capture_output=True, text=True)

    def stub(self) -> StubOpenCode:
        stub = StubOpenCode().start()
        self.addCleanup(stub.stop)
        self.env.update(OPENCODE_SERVER_URL=stub.url, OPENCODE_SERVER_PASSWORD=stub.password)
        return stub

    def test_router_queues_in_most_recent_session_of_this_checkout(self):
        stub = self.stub()
        root = str(self.root.resolve())
        stub.add_session("ses_old", root, 1000)
        stub.add_session("ses_recent", root, 3000)
        stub.add_session("ses_archived", root, 9000, archived=True)
        stub.add_session("ses_elsewhere", "/some/other/repo", 8000)
        row = {"id": "q1", "time": "2026-01-01T00:00:00", "status": "new",
               "prompt": "About sec.tex:2:\n\n> x\n\nWhy?\n"}
        path = self.write_inbox(row)
        res = self.router()
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(stub.violations, [])
        out = json.loads(res.stdout)
        self.assertEqual((out["session"], out["created"]), ("ses_recent", False))
        prompt = [r for r in stub.requests if r[1].endswith("/prompt")][0]
        self.assertEqual(prompt[3]["delivery"], "queue")
        self.assertTrue(prompt[3]["id"].startswith("msg_"))
        self.assertIn("preview question q1", prompt[3]["text"])
        self.assertIn("Why?", prompt[3]["text"])
        saved = json.loads(path.read_text())
        self.assertEqual((saved["status"], saved["session"]), ("delivered", "ses_recent"))
        # Idempotent: the same question again uses the same message id and session.
        self.write_inbox({**row, "session": "ses_recent"})
        self.assertEqual(self.router().returncode, 0)
        prompts = [r for r in stub.requests if r[1].endswith("/prompt")]
        self.assertEqual(prompts[0][3]["id"], prompts[1][3]["id"])
        self.assertEqual(len(stub.items), 1)
        self.assertNotIn(stub.password, res.stdout + res.stderr)

    def test_router_creates_a_questions_session_and_retries_failures(self):
        stub = self.stub()
        stub.add_session("ses_elsewhere", "/some/other/repo", 8000)
        stub.fail_prompts = 1
        path = self.write_inbox({"id": "q7", "time": "2026-01-01T00:00:00", "status": "new", "prompt": "Why?\n"})
        first = self.router()
        self.assertEqual(first.returncode, 1)                      # 502: kept in the inbox
        self.assertEqual(json.loads(path.read_text())["status"], "new")
        self.assertIn("502", json.loads(path.read_text())["error"])
        pinned = json.loads(path.read_text())["session"]
        self.assertEqual(set(stub.sessions), {"ses_elsewhere", pinned})   # created on the first attempt
        second = self.router()
        self.assertEqual(second.returncode, 0, second.stdout)
        self.assertEqual(stub.violations, [])
        out = json.loads(second.stdout)
        self.assertEqual(out["session"], pinned)
        created = stub.sessions[out["session"]]
        self.assertEqual(created["title"], f"[preview] {self.root.name}: questions")
        self.assertEqual(created["location"]["directory"], str(self.root.resolve()))
        self.assertTrue(out["session"].startswith("ses"))
        self.assertNotEqual(out["session"][7:], out["message"][7:])     # independent derivations
        self.assertIn(out["session"], self.router("--status").stdout)

    def test_router_reports_an_unreachable_server(self):
        path = self.write_inbox({"id": "q9", "time": "2026-01-01T00:00:00", "status": "new", "prompt": "Why?\n"})
        res = self.router()
        self.assertEqual(res.returncode, 1)
        row = json.loads(path.read_text())
        self.assertEqual(row["status"], "new")
        self.assertIn("unreachable", row["error"])
        self.assertIn("unavailable", self.router("--status").stdout)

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

    def test_server_stops_when_no_page_has_been_open_for_the_grace_period(self):
        port = free_port()
        out = self.root / ".agent-runtime" / "preview"
        p = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), "--port", str(port),
                              "--idle-exit", "0.05"],                          # 3 s grace
                             cwd=self.root, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        url = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                stream = urllib.request.urlopen(url + "/__events", timeout=30)   # an open preview tab
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail("watcher did not answer")
        stream.readline()
        time.sleep(5)                                    # longer than the grace, but a page is open
        self.assertIsNone(p.poll(), "stopped while a preview page was open")
        self.assertTrue((out / "url").exists())
        stream.close()                                   # the tab closes; noticed at the next keep-alive
        self.assertEqual(p.wait(timeout=40), 0)
        self.assertIn("no preview page open for 0.05 min: stopping", p.stdout.read())
        self.assertFalse((out / "url").exists())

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
        stub = self.stub()
        stub.add_session("ses_live", str(self.root.resolve()), 5000)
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
        self.assertEqual((q["delivery"]["delivered"], q["delivery"]["session"]), (True, "ses_live"))
        self.assertNotIn(stub.password, json.dumps(q))                # the browser never sees it
        self.assertEqual(stub.violations, [])
        sent = [r for r in stub.requests if r[1].endswith("/prompt")][0][3]
        self.assertIn("```tex\nThe stored elastic energy of the spring is quadratic", sent["text"])
        req = urllib.request.Request(url + "/__open", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"before": "in the", "word": "stretch",
                                                      "after": "with stiffness"}).encode())
        o = json.load(urllib.request.urlopen(req, timeout=5))
        self.assertEqual((o["file"], o["line"]), ("sec.tex", 3))
        self.assertEqual(json.loads((out / "open-request.json").read_text())["id"], o["id"])
        self.assertIn('fetch("/__open"', urllib.request.urlopen(url + "/__preview/preview.js", timeout=5).read().decode())
        # Hex dictation: the page posts a request for the hex-dictate plugin and reads its state back.
        self.assertEqual(json.load(urllib.request.urlopen(url + "/__dictate", timeout=5)), {})
        req = urllib.request.Request(url + "/__dictate", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"action": "start"}).encode())
        d = json.load(urllib.request.urlopen(req, timeout=5))
        self.assertEqual(json.loads((out / "dictate-request.json").read_text()), d)
        self.assertEqual(d["action"], "start")
        (out / "dictate-state.json").write_text(json.dumps({"id": d["id"], "state": "done", "text": "why"}))
        self.assertEqual(json.load(urllib.request.urlopen(url + "/__dictate", timeout=5))["text"], "why")
        req = urllib.request.Request(url + "/__dictate", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"action": "rm -rf"}).encode())
        self.assertIn("error", json.load(urllib.request.urlopen(req, timeout=5)))
        self.assertIn('fetch("/__dictate"', urllib.request.urlopen(url + "/__preview/preview.js", timeout=5).read().decode())
        req = urllib.request.Request(url + "/__rebuild", method="POST", data=b"")
        self.assertTrue(json.load(urllib.request.urlopen(req, timeout=5))["queued"])


if __name__ == "__main__":
    unittest.main()
