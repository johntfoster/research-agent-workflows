"""Tests for preview questions sent to OpenClaw (ask_router.py, openclaw_api.py) with a stand-in CLI.

No test reaches a real Gateway: PREVIEW_OPENCLAW_CLI is always the stub."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

import test_preprint_site as base
from opencode_stub import StubOpenCode
from test_preview import free_port

TOOLS = base.TOOLS
sys.path[:0] = [str(TOOLS), str(TOOLS.parent)]
import ask_router  # noqa: E402
import openclaw_api  # noqa: E402

STUB = Path(__file__).resolve().parent / "openclaw_stub.py"
HOSTILE = ("$(touch pwned) `touch pwned`; touch pwned && '\"\\ \n/status\n/model evil\n--admin\n"
           "\x00\x1b[31m é \ud800 {\"queueMode\":\"interrupt\"}")


def clean_env(**extra) -> dict:
    drop = ("OPENCODE_", "OPENCLAW_", "PREVIEW_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env.update(OPENCODE_SERVER_URL="http://127.0.0.1:9", OPENCODE_SERVER_PASSWORD="unused",
               PREVIEW_OPENCLAW_CLI=str(STUB), **extra)
    return env


class OpenClawTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "paper"
        self.root.mkdir()
        self.state = self.base / "state.json"
        self.write(sessions=[], calls=[], runs={})
        self.env = clean_env(OPENCLAW_STUB=str(self.base), PREPRINT_SITE_ROOT=str(self.root),
                             PREVIEW_QUESTION_TARGET="openclaw")

    # --- helpers ---
    def read(self) -> dict:
        return json.loads(self.state.read_text())

    def write(self, **changes):
        old = self.read() if self.state.exists() else {}
        self.state.write_text(json.dumps({**old, **changes}))

    def session(self, name, where=None, **extra) -> dict:
        return {"key": f"agent:react:{name}", "agentId": "react", "sessionId": f"id-{name}", "kind": "direct",
                "classification": "direct", "createdVia": "operator", "spawnDepth": 0, "archived": False,
                "isBackground": False, "workspaceDir": str(where or self.root), **extra}

    def ask(self, qid="q1", prompt="Why?\n", target="openclaw", **extra):
        path = ask_router.inbox(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"id": qid, "time": "2026-01-01T00:00:00", "status": "new", "prompt": prompt, **extra}
        with path.open("a") as fh:
            fh.write(json.dumps({**row, "target": target} if target else row) + "\n")

    def rows(self) -> list[dict]:
        return [json.loads(line) for line in ask_router.inbox(self.root).read_text().splitlines()]

    def deliver(self, **env) -> list[dict]:
        with mock.patch.dict(os.environ, {**self.env, **env}, clear=True):
            return ask_router.deliver_pending(self.root)

    def sends(self) -> list[dict]:
        return [p for method, p in self.read()["calls"] if method == "chat.send"]

    def refused(self, *words, **env) -> dict:
        """One attempt that must send nothing and keep the question with a visible error."""
        res = self.deliver(**env)[-1]
        self.assertFalse(res["delivered"])
        row = self.rows()[-1]
        self.assertEqual((row["status"], row["error"]), ("new", res["error"]))
        self.assertNotIn("openclaw", row)
        self.assertEqual(self.sends(), [])
        for word in words:
            self.assertIn(word, res["error"])
        return res

    # --- delivery ---
    def test_success_queues_one_turn_in_this_checkouts_chat(self):
        self.write(sessions=[self.session("chat"), self.session("other", "/some/other/repo")])
        self.ask()
        res = self.deliver()[0]
        self.assertEqual((res["delivered"], res["session"], res["created"]), (True, "agent:react:chat", False))
        sent = self.sends()[0]
        self.assertEqual((sent["queueMode"], sent["expectedSessionId"]), ("followup", "id-chat"))
        self.assertTrue(sent["message"].startswith("PREVIEW QUESTION"))
        self.assertIn("[preview question q1", sent["message"])
        self.assertEqual(self.rows()[0]["status"], "delivered")
        self.assertEqual(self.deliver(), [])                    # nothing left to send
        self.assertEqual(len(self.sends()), 1)

    def test_retry_after_a_timeout_does_not_duplicate(self):
        self.write(sessions=[self.session("chat")], mode="accept-then-hang")
        self.ask()
        with mock.patch.object(openclaw_api, "PROCESS_SECONDS", 1.5):
            first = self.deliver()[0]
        self.assertIn("in time", first["error"])
        self.assertEqual(self.rows()[0]["openclaw"], {"key": "agent:react:chat", "sessionId": "id-chat",
                                                       "title": "untitled chat"})
        listed = subprocess.run([sys.executable, str(TOOLS / "ask_inbox.py"), "--peek"], env=self.env,
                                capture_output=True, text=True, check=True).stdout
        self.assertIn("may already have arrived in OpenClaw session agent:react:chat", listed)
        # A second chat opened meanwhile must not attract the retry, even on screen.
        self.write(mode=None, presence=[self.window("new")], sessions=[self.session("new"), self.session("chat")])
        self.assertTrue(self.deliver()[0]["delivered"])
        one, two = self.sends()
        self.assertEqual(one, two)
        self.assertEqual(len(self.read()["runs"]), 1)

    def test_target_is_saved_before_sending(self):
        self.write(sessions=[self.session("chat")])
        self.ask()
        seen = []
        with mock.patch.object(openclaw_api.Client, "send", lambda *a: seen.append(self.rows()[0]) or {}):
            self.deliver()
        self.assertEqual(seen[0]["openclaw"]["key"], "agent:react:chat")

    def test_reset_chat_after_a_timeout_is_reported_not_resent(self):
        self.write(sessions=[self.session("chat")])
        self.ask(openclaw={"key": "agent:react:chat", "sessionId": "id-before-reset"})
        for _ in range(2):
            self.assertIn("may have arrived", self.deliver()[0]["error"])
        self.assertEqual(self.read()["runs"], {})
        self.assertEqual(self.rows()[0]["openclaw"]["sessionId"], "id-before-reset")

    def test_a_certain_refusal_lets_the_next_attempt_choose_again(self):
        self.write(sessions=[self.session("chat")], mode="busy")
        self.ask()
        self.assertIn("restarting", self.deliver()[0]["error"])
        self.assertNotIn("openclaw", self.rows()[0])
        self.write(sessions=[self.session("next")], mode=None)
        self.assertEqual(self.deliver()[0]["session"], "agent:react:next")

    def test_failed_input_says_to_ask_again(self):
        self.write(sessions=[self.session("chat")], mode="input-failed")
        self.ask()
        self.assertIn("ask the question again", self.deliver()[0]["error"])

    def test_gateway_unavailable_keeps_the_question_and_hides_credentials(self):
        self.write(sessions=[self.session("chat")], mode="down")
        self.ask()
        res = self.refused("not reachable")
        self.write(mode="garbage")
        res2 = self.refused("sessions.list failed")
        self.assertNotIn("SECRET", json.dumps([res, res2, self.rows()]))
        self.write(mode=None)
        self.assertTrue(self.deliver()[0]["delivered"])

    def test_missing_cli_and_subagent_shell_are_reported(self):
        self.ask()
        self.refused("not found", PREVIEW_OPENCLAW_CLI="no-such-openclaw")
        self.write(sessions=[self.session("chat")])
        self.refused("subagent", OPENCLAW_SUBAGENT_EXEC="1")
        self.assertEqual(self.sends(), [])

    # --- choosing the session ---
    def test_only_a_persons_open_chat_in_this_checkout_counts(self):
        unfit = {
            "wrong checkout": self.session("a", self.base / "paper-2"),
            "parent folder": self.session("b", self.base),
            "no checkout": self.session("c", workspaceDir=None),
            "archived": self.session("d", archived=True),
            "subagent": self.session("subagent:e", classification="subagent", spawnDepth=1),
            "visible child": self.session("dashboard:f", createdVia="spawn", spawnedBy="agent:react:x"),
            "cron": self.session("cron:g", classification="cron", createdVia="cron", isBackground=True),
            "scripted run": self.session("h", classification="custom", createdVia="run"),
            "group": self.session("i", kind="group"),
        }
        self.ask()
        for name, row in unfit.items():
            with self.subTest(name):
                self.write(sessions=[row])
                self.refused("no OpenClaw chat", str(self.root))
                if name != "visible child":
                    self.refused("cannot be used", PREVIEW_OPENCLAW_SESSION=row["key"])
        self.write(sessions=[{**self.session("j"), "key": "agent:main:j", "agentId": "main"}])
        self.refused("no OpenClaw chat")
        self.write(sessions=[*unfit.values(), self.session("chat")])
        self.assertEqual(self.deliver()[0]["session"], "agent:react:chat")

    def window(self, *names, person="p1", at=1000, **extra) -> dict:
        """A presence row of one dashboard window with these chats open."""
        return {"clientId": "openclaw-control-ui", "mode": "webchat", "reason": "connect", "ip": "192.0.2.7",
                "host": "SECRET-HOST", "user": {"id": person, "name": "SECRET-NAME"}, "connectionLastActivityAt": at,
                "watchedSessions": [f"agent:react:{n}" for n in names], **extra}

    def goes_to(self, name, **row) -> dict:
        self.ask(f"n{len(self.sends())}", **row)
        res = self.deliver()[-1]
        self.assertEqual((res["delivered"], res.get("session")), (True, f"agent:react:{name}"), res)
        return res

    def person(self, name, used=0, who="p1", **extra) -> dict:
        return self.session(name, lastInteractionAt=used, owner={"actor": {"id": who}}, **extra)

    def test_each_question_follows_the_chat_open_now(self):
        kid = self.person("dashboard:kid", 1, createdVia="spawn", spawnedBy="agent:react:x", spawnDepth=1)
        self.write(sessions=[self.person("a", 100), self.person("b", 900), kid], presence=[self.window("a")])
        self.goes_to("a")                                                   # one open, though b was used later
        self.write(presence=[self.window("dashboard:kid")])
        self.goes_to("dashboard:kid")                                       # opened by an agent, on screen now
        self.write(presence=[self.window("a", "b")])
        self.goes_to("b")                                                   # both in one window: used last
        self.write(presence=[self.window("b", at=10), self.window("a", at=20)])
        self.goes_to("a")                                                   # the window used last

    def test_with_no_chat_open_the_one_a_person_used_last_is_chosen(self):
        self.write(sessions=[self.person("a", 500, lastReadAt=510), self.person("b", 400),
                             # another session wrote to this one; nobody has opened it since
                             self.person("c", 900, lastReadAt=300),
                             self.person("dashboard:kid", 999, createdVia="spawn", spawnDepth=1)])
        ignored = [self.window("b", reason="disconnect"), self.window("b", clientId="node-host")]
        for presence in ([], [self.window()], ignored, "down", {"rows": []}, [None, 3, {"clientId": 1}],
                         [{**self.window("b"), "watchedSessions": "agent:react:b"}], [self.window("b", person="p2")]):
            with self.subTest(presence=str(presence)[:60]):
                self.write(presence=presence)
                self.goes_to("a")

    def test_slow_presence_does_not_hold_up_the_choice(self):
        self.write(sessions=[self.person("a", 1)])
        real = subprocess.run

        def slow(argv, **kw):
            if "system-presence" in argv:
                self.assertLessEqual(kw["timeout"], openclaw_api.PRESENCE_SECONDS)
                raise subprocess.TimeoutExpired(argv, kw["timeout"])
            return real(argv, **kw)
        with mock.patch.object(openclaw_api.subprocess, "run", slow):
            self.goes_to("a")

    def test_an_open_chat_that_does_not_fit_is_never_used(self):
        bad = [self.person("away", 9, workspaceDir="/other"), self.person("gone", 9, archived=True),
               self.person("subagent:s", 9, classification="subagent", spawnDepth=1),
               self.person("cron:c", 9, classification="cron", createdVia="cron", isBackground=True)]
        self.write(sessions=bad, presence=[self.window("away", "gone", "subagent:s", "cron:c", "unknown")])
        self.ask()
        self.refused("no OpenClaw chat")
        self.write(sessions=[*bad, self.person("a", 1)])
        self.assertEqual(self.deliver()[0]["session"], "agent:react:a")

    def test_the_chat_shown_in_the_box_gets_the_question(self):
        self.write(sessions=[self.person("a", 1, displayName="Chat A"), self.person("b", 9)], presence=[self.window("b")])
        res = self.goes_to("a", shown="agent:react:a")                      # b came to the front after the box opened
        self.assertEqual((res["title"], res["moved"]), ("Chat A", False))
        for why, a in {"archived": self.person("a", archived=True), "moved": self.person("a", workspaceDir="/other"),
                       "deleted": self.person("x", workspaceDir="/other")}.items():
            with self.subTest(why):
                self.write(sessions=[a, self.person("b", 9)])
                self.assertTrue(self.goes_to("b", shown="agent:react:a")["moved"])
        self.goes_to("b", shown="agent:main:main")                          # the page cannot name any chat it likes

    def test_target_shown_to_the_page_carries_no_other_chat_or_presence_data(self):
        self.write(sessions=[self.person("a", 1, displayName="Chat A"), self.person("b", 9)], presence=[self.window("a")])
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ask_router.describe_target(self.root),
                             {"app": "OpenClaw", "session": "agent:react:a", "title": "Chat A"})

    def test_explicit_key_setting_is_a_pin(self):
        self.write(sessions=[self.person("one", 1), self.person("two", 2)], presence=[self.window("two")])
        self.ask()
        self.refused("was not found", PREVIEW_OPENCLAW_SESSION="agent:react:typo")
        self.assertEqual(self.deliver(PREVIEW_OPENCLAW_SESSION="agent:react:one")[0]["session"], "agent:react:one")

    # --- binding with start_preview.py ---
    def bind(self, *args):
        """bind() alone, so no server is needed."""
        code = (f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import start_preview as s, types;"
                "a = dict(session=None, follow=False, portal=None, unbind=False); a.update(eval(sys.argv[1]));"
                "s.bind(types.SimpleNamespace(**a))")
        return subprocess.run([sys.executable, "-c", code, repr(dict(args))], cwd=self.root,
                              env=self.env, capture_output=True, text=True)

    def test_binding_wins_over_every_other_choice_and_can_move(self):
        self.write(sessions=[self.session("one", displayName="Tau review"), self.session("two"),
                             self.session("dashboard:kid", createdVia="spawn", spawnedBy="agent:react:x", spawnDepth=1)])
        self.env.pop("PREVIEW_QUESTION_TARGET")
        res = self.bind(("session", "agent:react:one"), ("portal", "https://desk.example.net:35551/?openclaw_portal=SECRET"))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Tau review", res.stderr)
        saved = ask_router.route_file(self.root).read_text()
        self.assertEqual(json.loads(saved), {"session": "agent:react:one", "origin": "https://desk.example.net:35551"})
        with mock.patch.dict(os.environ, {**self.env, "PREVIEW_OPENCLAW_SESSION": "agent:react:two"}, clear=True):
            self.assertEqual(ask_router.current_target(self.root), "openclaw")
            self.assertEqual(ask_router.describe_target(self.root),
                             {"app": "OpenClaw", "session": "agent:react:one", "title": "Tau review"})
        self.ask("a")
        self.assertEqual(self.deliver()[0]["session"], "agent:react:one")
        # A chat an agent opened for a person is accepted by name; the portal is kept.
        self.assertEqual(self.bind(("session", "agent:react:dashboard:kid")).returncode, 0)
        self.assertEqual(ask_router.route(self.root)["origin"], "https://desk.example.net:35551")
        self.ask("b")
        self.assertEqual(self.deliver()[0]["session"], "agent:react:dashboard:kid")
        self.assertEqual(self.bind(("unbind", True)).returncode, 0)
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ask_router.current_target(self.root), "opencode")

    def test_follow_replaces_a_pin_and_keeps_the_portal(self):
        self.write(sessions=[self.person("one", 1), self.person("two", 2)], presence=[self.window("two")])
        self.env.pop("PREVIEW_QUESTION_TARGET")
        self.env["PREVIEW_OPENCLAW_SESSION"] = "agent:react:one"            # an old pin in the environment
        self.bind(("session", "agent:react:one"), ("portal", "https://desk.example.net:35551"))
        self.goes_to("one")
        self.assertEqual(self.bind(("follow", True)).returncode, 0)
        self.assertEqual(ask_router.route(self.root), {"follow": True, "origin": "https://desk.example.net:35551"})
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(ask_router.current_target(self.root), "openclaw")
        self.goes_to("two")
        self.write(presence=[self.window("one")])
        self.goes_to("one")
        self.bind(("session", "agent:react:two"))
        self.assertEqual(set(ask_router.route(self.root)), {"session", "origin"})
        self.goes_to("two")

    def test_a_worktree_uses_the_chat_of_the_main_checkout(self):
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True,  # noqa: E731
                                        capture_output=True)
        main, tree = self.root, self.base / "review"
        git("init", "-q", str(main))
        git("-C", str(main), "commit", "-q", "--allow-empty", "-m", "x")
        git("-C", str(main), "worktree", "add", "-q", str(tree), "-b", "review")
        self.assertEqual(openclaw_api.checkouts(tree), [tree, main])
        self.assertEqual(openclaw_api.checkouts(main), [main])
        self.write(sessions=[self.session("main"), self.session("away", "/other")])
        self.root = tree
        self.ask()
        self.assertEqual(self.deliver()[0]["session"], "agent:react:main")
        self.assertIn(str(tree), self.sends()[0]["message"])            # the chat is told where the files are
        self.write(sessions=[self.session("main", main, lastInteractionAt=9, lastReadAt=9), self.session("tree")])
        self.ask("q2")
        self.assertEqual(self.deliver()[-1]["session"], "agent:react:tree")   # its own chat comes first
        self.assertNotIn("another checkout", self.sends()[1]["message"])
        self.root = main                                                # never the other way round
        self.write(sessions=[self.session("tree", tree)], calls=[])
        self.ask()
        self.refused("works in")

    def test_a_bad_binding_changes_nothing(self):
        self.write(sessions=[self.session("chat"), self.session("away", "/other"), self.session("gone", archived=True),
                             self.session("subagent:s", classification="subagent")])
        self.assertEqual(self.bind(("session", "agent:react:chat")).returncode, 0)
        before = ask_router.route_file(self.root).read_text()
        for key, why in (("typo", "not found"), ("away", "another checkout"), ("gone", "archived"),
                         ("subagent:s", "subagent")):
            res = self.bind(("session", f"agent:react:{key}"))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn(why, res.stderr)
        for url in ("*", "https://*.example.net", "desk.example.net", "file:///x"):
            self.assertIn("nothing changed", self.bind(("portal", url)).stderr)
        self.assertEqual(ask_router.route_file(self.root).read_text(), before)
        self.write(sessions=[self.session("other")])           # the bound chat is gone: never pick another
        self.ask()
        self.refused("chosen session agent:react:chat was not found")

    def test_symlinked_checkout_and_later_pages_match(self):
        link = self.base / "link"
        link.symlink_to(self.root)
        self.write(page=1, sessions=[self.session("x", "/elsewhere"), self.session("y", "/elsewhere"),
                                     self.session("chat", link)])
        self.ask()
        self.assertEqual(self.deliver()[0]["session"], "agent:react:chat")

    # --- untrusted text and targets ---
    def test_hostile_text_stays_data(self):
        self.write(sessions=[self.session("chat")])
        self.ask(prompt=HOSTILE)
        before = set(self.base.iterdir())
        with mock.patch.object(os, "getcwd", return_value=str(self.base)):
            self.assertTrue(self.deliver()[0]["delivered"])
        sent = self.sends()[0]
        self.assertIn("$(touch pwned) `touch pwned`; touch pwned && '\"\\ \n/ status\n/ model evil\n--admin", sent["message"])
        self.assertNotRegex(sent["message"], r"[\x00\x1b]")
        self.assertEqual(sent["queueMode"], "followup")
        self.assertEqual(set(self.base.iterdir()), before)
        self.assertFalse(Path("pwned").exists())

    def test_commands_and_skill_references_are_inert_and_tex_stays_legible(self):
        for text, want in {
            "/model evil": "/ model evil",
            "see /think high\n\t/STATUS: x\u00a0/id\ufeff/exec host=x": "see / think high\n\t/ STATUS: x\u00a0/ id\ufeff/ exec host=x",
            "\x0b/status \x00/help": "/ status / help",         # control characters go first
            "use $github and $gog:": "use $ github and $ gog:",
            r"energy $x^2$, $k$ and $\alpha$ at $T_0$": r"energy $ x^2$, $ k$ and $\alpha$ at $T_0$",
            r"\\$x$ but \$name": r"\\$ x$ but \$name",
            r"$$a/b$$ and/or $W/L$ //status https://a.b/status $HOME 1 / 2 sec.tex:2":
                r"$$ a/b$$ and/or $W/L$ //status https://a.b/status $HOME 1 / 2 sec.tex:2",
        }.items():
            with self.subTest(text):
                got = openclaw_api.plain_text(text)
                self.assertEqual(got, want)
                self.assertEqual(openclaw_api.plain_text(got), got)
        self.write(sessions=[self.session("chat")])
        self.ask(prompt="> $k$ is\n\n/model evil\n")
        self.deliver()
        self.assertTrue(self.sends()[0]["message"].startswith("PREVIEW QUESTION"))
        self.assertTrue(self.sends()[0]["message"].endswith("> $ k$ is\n\n/ model evil\n"))

    def test_admin_only_fields_are_refused_by_the_stub_and_never_sent(self):
        self.write(sessions=[self.session("chat")])
        with mock.patch.dict(os.environ, self.env, clear=True):
            client = openclaw_api.Client()
            base_params = {"sessionKey": "agent:react:chat", "sessionId": "id-chat", "expectedSessionId": "id-chat",
                           "message": "m", "idempotencyKey": "i", "queueMode": "followup"}
            with self.assertRaisesRegex(openclaw_api.OpenClawError, "system provenance fields require admin scope"):
                client.call("chat.send", {**base_params, "suppressCommandInterpretation": True})
            client.send("agent:react:chat", "id-chat", "m", "i")
        self.assertEqual(self.sends()[-1], base_params)

    def test_question_pinned_by_a_scope_refusal_is_delivered_by_a_retry(self):
        self.write(sessions=[self.session("chat")], mode="refuse-admin")
        self.ask()
        self.assertIn("require admin scope", self.deliver()[0]["error"])
        row = self.rows()[0]
        self.assertEqual((row["status"], row["openclaw"]["key"]), ("new", "agent:react:chat"))
        self.write(mode=None)
        self.assertTrue(self.deliver()[0]["delivered"])
        one, two = self.sends()
        self.assertEqual(one["idempotencyKey"], two["idempotencyKey"])
        self.assertEqual(list(self.read()["runs"]), [one["idempotencyKey"]])
        self.assertEqual(self.rows()[0]["message"], one["idempotencyKey"])

    def test_too_long_a_question_is_reported(self):
        self.write(sessions=[self.session("chat")])
        self.ask(prompt="x" * 130_000)
        self.refused("too long")

    def test_each_question_goes_only_to_its_own_target(self):
        opencode = StubOpenCode().start()
        self.addCleanup(opencode.stop)
        opencode.add_session("ses_live", str(self.root), 1000)
        self.write(sessions=[self.session("chat")])
        self.ask("old", target=None)                    # recorded before the setting existed
        self.ask("oc", target="opencode")
        self.ask("claw")
        res = self.deliver(OPENCODE_SERVER_URL=opencode.url, OPENCODE_SERVER_PASSWORD=opencode.password)
        self.assertEqual([r["session"] for r in res], ["ses_live", "ses_live", "agent:react:chat"])
        self.assertEqual(len(opencode.items), 2)
        self.assertEqual([s["message"].count("question claw") for s in self.sends()], [1])
        # OpenClaw failing never falls back to OpenCode.
        self.write(mode="down")
        self.ask("claw2")
        self.assertFalse(self.deliver(OPENCODE_SERVER_URL=opencode.url,
                                      OPENCODE_SERVER_PASSWORD=opencode.password)[0]["delivered"])
        self.assertEqual(len(opencode.items), 2)

    def test_setting_defaults_to_opencode_and_rejects_typos(self):
        self.assertEqual(ask_router.target_from_environment({}), "opencode")
        self.assertEqual(ask_router.target_from_environment({"PREVIEW_QUESTION_TARGET": " OpenClaw "}), "openclaw")
        with self.assertRaises(ValueError):
            ask_router.target_from_environment({"PREVIEW_QUESTION_TARGET": "both"})

    def test_status_names_the_target_or_the_reason(self):
        run = lambda: subprocess.run([sys.executable, str(TOOLS / "ask_router.py"), "--status"],  # noqa: E731
                                     env=self.env, capture_output=True, text=True)
        self.assertIn("no target", run().stdout)
        self.write(sessions=[self.session("chat")])
        res = run()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("agent:react:chat", res.stdout)
        self.assertEqual(self.sends(), [])


class ServerTests(unittest.TestCase):
    def serve(self, **env):
        fixture = base.PreprintSiteTests(methodName="setUp")
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root = Path(fixture.root).resolve()
        state = root.parent / f"{root.name}-stub"
        state.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(state))
        chat = {"key": "agent:react:chat", "agentId": "react", "sessionId": "s1", "kind": "direct",
                "classification": "direct", "createdVia": "operator", "workspaceDir": str(root)}
        (state / "state.json").write_text(json.dumps({"sessions": [chat], "calls": [], "runs": {}}))
        port = free_port()
        p = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), "--port", str(port)], cwd=root,
                             env=clean_env(OPENCLAW_STUB=str(state), PREPRINT_SITE_ROOT=str(root), **env),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 10)
        self.addCleanup(p.terminate)
        return p, f"http://127.0.0.1:{port}", state / "state.json"

    def ask(self, url) -> dict:
        req = urllib.request.Request(url + "/__ask", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"text": "x", "question": HOSTILE}).encode())
        for _ in range(50):
            try:
                return json.load(urllib.request.urlopen(req, timeout=20))
            except OSError:
                time.sleep(0.2)
        self.fail("no answer from the preview")

    def test_page_question_reaches_openclaw_when_selected(self):
        _, url, state = self.serve(PREVIEW_QUESTION_TARGET="openclaw")
        q = self.ask(url)
        self.assertEqual((q["target"], q["delivery"]["delivered"], q["delivery"]["session"]),
                         ("openclaw", True, "agent:react:chat"), q)
        self.assertEqual(len(json.loads(state.read_text())["runs"]), 1)

    def request(self, url, path, body=None, status=200, **headers):
        req = urllib.request.Request(url + path, headers={"Content-Type": "application/json", **headers},
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                got, text = res.status, res.read()
        except urllib.error.HTTPError as exc:
            got, text = exc.code, exc.read()
            exc.close()
        self.assertEqual(got, status, text)
        return json.loads(text)

    def test_running_preview_can_be_bound_and_opened_through_a_portal(self):
        # A portal keeps the browser's Origin, and sends Host localhost:<port> of its own.
        portal = "https://desk.example.net:35551"
        fake = Path(tempfile.mkdtemp())                         # an ssh that reaches nothing
        self.addCleanup(lambda: __import__("shutil").rmtree(fake))
        (fake / "ssh").write_text("#!/bin/sh\nexit 255\n")
        (fake / "ssh").chmod(0o755)
        _, url, state = self.serve(PREVIEW_DESKTOP_ROUTE="direct", PREVIEW_DESKTOP_HOST="desk.invalid",
                                   PATH=f"{fake}:{os.environ['PATH']}")
        self.ask(url)                                           # up, and still OpenCode
        root = Path(json.load(urllib.request.urlopen(url + "/__state"))["root"])
        version = json.load(urllib.request.urlopen(url + "/__state"))["version"]
        (root / ".agent-runtime/preview/url").write_text(url + "/\n")
        through = {"Host": f"localhost:{url.rsplit(':', 1)[1]}", "Origin": portal}
        question = {"text": "x", "question": "Why?"}
        self.request(url, "/__dictate", {"action": "stop"}, 403, **through)
        res = subprocess.run([sys.executable, str(TOOLS / "start_preview.py"), "--session", "agent:react:chat",
                              "--portal", portal + "/?openclaw_portal=SECRET"], cwd=root, capture_output=True, text=True,
                             env=clean_env(OPENCLAW_STUB=str(state.parent), PREPRINT_SITE_ROOT=str(root)))
        self.assertEqual((res.returncode, res.stdout.strip()), (0, url + "/"), res.stderr)
        self.assertEqual(self.request(url, "/__target")["session"], "agent:react:chat")
        self.assertEqual(self.request(url, "/__ask", question, **through)["delivery"]["session"], "agent:react:chat")
        self.assertIn("id", self.request(url, "/__dictate", {"action": "stop"}, **through))
        self.assertIn("located", self.request(url, "/__open", {"word": "zzz"}, **through))
        self.assertEqual(self.request(url, "/__state", **through)["version"], version)      # not rebuilt
        # Only that exact origin, and only as JSON.
        sent = len(json.loads(state.read_text())["runs"])
        for origin in ("https://desk.example.net", "https://desk.example.net:35552", "http://desk.example.net:35551",
                       "https://evil.example", "null"):
            for path, body in (("/__ask", question), ("/__dictate", {"action": "start"}), ("/__open", {"word": "x"})):
                self.request(url, path, body, 403, **{**through, "Origin": origin})
        self.request(url, "/__ask", question, 403, **{**through, "Content-Type": "text/plain"})
        self.request(url, "/__ask", question, 403, Host="rebound.example", Origin="http://rebound.example")
        self.assertEqual(len(json.loads(state.read_text())["runs"]), sent)

    def test_running_preview_switches_from_pinned_to_following(self):
        _, url, state = self.serve()
        self.ask(url)
        root = Path(json.load(urllib.request.urlopen(url + "/__state"))["root"])
        (root / ".agent-runtime/preview/url").write_text(url + "/\n")
        data = json.loads(state.read_text())
        data["sessions"].append({**data["sessions"][0], "key": "agent:react:other", "displayName": "Other"})
        data["presence"] = [{"clientId": "openclaw-control-ui", "watchedSessions": ["agent:react:other"]}]
        state.write_text(json.dumps(data))
        start = lambda *a: subprocess.run([sys.executable, str(TOOLS / "start_preview.py"), *a], cwd=root,  # noqa: E731
                                          capture_output=True, text=True,
                                          env=clean_env(OPENCLAW_STUB=str(state.parent), PREPRINT_SITE_ROOT=str(root)))
        self.assertEqual(start("--session", "agent:react:chat").returncode, 0)
        self.assertEqual(self.request(url, "/__target")["session"], "agent:react:chat")
        self.assertEqual(start("--follow").returncode, 0)
        self.assertEqual(self.request(url, "/__target"), {"app": "OpenClaw", "session": "agent:react:other", "title": "Other"})
        body = {"text": "x", "question": "Why?"}
        self.assertEqual(self.request(url, "/__ask", {**body, "session": "agent:react:chat"})["delivery"]["title"],
                         "untitled chat")
        for bad in ("agent:react:nope", 7, ["x"], None):
            self.assertEqual(self.request(url, "/__ask", {**body, "session": bad})["delivery"]["session"], "agent:react:other")

    def test_saved_settings_survive_a_restart_and_the_shell_wins(self):
        fixture = base.PreprintSiteTests(methodName="setUp")
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root = Path(fixture.root).resolve()

        def start(*args, **env):
            return subprocess.run([sys.executable, str(TOOLS / "start_preview.py"), *args], cwd=root, text=True,
                                  env=clean_env(PREPRINT_SITE_ROOT=str(root), **env), capture_output=True)
        run = ("--", "--port", str(free_port()))
        self.addCleanup(start, "--stop")
        first = start("--save-settings", *run, PREVIEW_DESKTOP_ROUTE="direct", PREVIEW_DESKTOP_HOST="desk.invalid")
        self.assertEqual(first.returncode, 0, first.stderr)
        saved = root / ".agent-runtime/preview/settings.json"
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("desk.invalid", first.stderr)
        state = lambda: json.load(urllib.request.urlopen((root / ".agent-runtime/preview/url").read_text().strip() + "__state"))  # noqa: E731
        for env, desktop in (({}, "direct"), ({"PREVIEW_DESKTOP_ROUTE": "plugin"}, None)):
            self.assertEqual(start("--stop").returncode, 0)
            self.assertEqual(start(*run, **env).returncode, 0)
            self.assertEqual(state().get("desktop"), desktop)
        saved.write_text("[broken")
        self.assertEqual(start("--stop").returncode, 0)                     # still possible
        self.assertIn("settings.json", start(*run).stderr)

    def test_a_preview_started_in_openclaw_asks_openclaw(self):
        fixture = base.PreprintSiteTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root = Path(fixture.root).resolve()

        def start(*args, **env):
            return subprocess.run([sys.executable, str(TOOLS / "start_preview.py"), *args], cwd=root, text=True,
                                  env=clean_env(PREPRINT_SITE_ROOT=str(root), **env), capture_output=True)
        self.addCleanup(start, "--stop")
        run = ("--", "--port", str(free_port()))
        self.assertEqual(start(*run, OPENCLAW_SHELL="1", PREVIEW_QUESTION_TARGET="opencode").returncode, 0)
        self.assertEqual(ask_router.route(root), {})                    # an explicit setting wins
        start("--stop")
        self.assertEqual(start(*run).returncode, 0)
        self.assertEqual(ask_router.route(root), {})                    # outside OpenClaw nothing changes
        self.assertEqual(start(*run, OPENCLAW_SHELL="1").returncode, 0)
        self.assertEqual(ask_router.route(root), {})                    # nor for a running preview
        start("--stop", OPENCLAW_SHELL="1")
        self.assertEqual(start(*run, OPENCLAW_SHELL="1").returncode, 0)
        self.assertTrue(ask_router.route(root)["follow"])

    def test_default_never_calls_openclaw(self):
        _, url, state = self.serve()
        q = self.ask(url)
        self.assertEqual((q["target"], q["delivery"]["delivered"]), ("opencode", False))   # no server in the tests
        self.assertIn("OpenCode", q["delivery"]["error"])
        self.assertEqual(json.loads(state.read_text())["calls"], [])

    def test_unknown_target_stops_the_server_at_start(self):
        p, _, _ = self.serve(PREVIEW_QUESTION_TARGET="both")
        self.assertEqual(p.wait(timeout=20), 2)
        self.assertIn("PREVIEW_QUESTION_TARGET", p.stdout.read())


if __name__ == "__main__":
    unittest.main()
