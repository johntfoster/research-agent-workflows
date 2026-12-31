"""Tests for the preview's direct desktop route (desktop_direct.py) with stand-ins for ssh, Hex and the terminal.

The stand-in ssh joins its arguments and gives them to a login shell, as sshd does, so the
quoting is tested through real shells (fish too, where it is installed). No test reaches
another machine, a microphone or a display."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

import test_preprint_site as base
from test_preview import free_port

TOOLS = base.TOOLS
sys.path.insert(0, str(TOOLS))
import desktop_direct as dd  # noqa: E402

SHELLS = [s for s in (shutil.which(n) for n in ("fish", "bash", "dash", "sh")) if s]
NASTY = ["plain", "", "two words", "it's", 'say "hi"', "back\\slash", "end\\", "\\'", "\\\\'x", "$HOME", "$(touch pwned)",
         "`touch pwned`", "; touch pwned", "a && touch pwned", "| touch pwned", "> pwned", "~", "*", "{a,b}", "%self",
         "(touch pwned)", "#c", "-oProxyCommand=touch pwned", "é ü", "!!", "a=b", "&"]

SSH = r"""#!/bin/bash
# Stand-in ssh: records its arguments, then runs the joined command in the login shell.
printf '%s\0' "$@" >> "$FAKE/ssh.log"; printf '\n' >> "$FAKE/ssh.log"
mode=$(cat "$FAKE/mode" 2>/dev/null)
if [ "$mode" = unreachable ]; then echo "ssh: connect to host desk port 22: No route to host" >&2; exit 255; fi
if [ "$mode" = hang ]; then sleep 20; fi
while [ $# -gt 0 ]; do case $1 in -o) shift 2 ;; -*) shift ;; *) break ;; esac; done
shift
exec "$FAKE_SHELL" -c "$*"
"""
HEX = r"""#!/bin/bash
echo "$*" >> "$FAKE/hex.log"
[ -p /dev/stdin ] && echo "hex saw the script on stdin" >> "$FAKE/hex.log"
case "$(cat "$FAKE/hexmode" 2>/dev/null)" in
  down) echo "Hex isn't running" >&2; exit 3 ;;
  silent) [ "$2" = stop ] && exit 4 ;;
  refuse) echo "no microphone" >&2; exit 1 ;;
  slow) [ "$2" = cancel ] || sleep 30 ;;
esac
[ "$2" = stop ] && echo "why is \$x\$ 'quadratic'?"
exit 0
"""
TERMINAL = r"""#!/bin/bash
# Stand-in terminal: records the session it was given and runs its program.
if [ "$(cat "$FAKE/termmode" 2>/dev/null)" = broken ]; then echo "failed to connect to display" >&2; exit 1; fi
echo "$WAYLAND_DISPLAY $XDG_RUNTIME_DIR" > "$FAKE/term.log"
"$@"
"""
EDITOR = r"""#!/bin/bash
{ pwd; printf '%s\n' "$@"; } > "$FAKE/editor.tmp"; mv "$FAKE/editor.tmp" "$FAKE/editor.log"
"""
# The session environment as `systemctl --user` reports it; the socket name comes from here.
SYSTEMCTL = "#!/bin/bash\necho WAYLAND_DISPLAY=wayland-7\necho \"XDG_CURRENT_DESKTOP=\\$'odd value'\"\n"


# The tests talk to loopback only: never through a proxy from the environment.
DIRECT_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def marked_processes(marker: str) -> list[int]:
    """Live processes started with `marker` (NAME=value) in their environment, except this one."""
    found = []
    for d in Path("/proc").glob("[0-9]*"):
        try:
            if int(d.name) != os.getpid() and marker.encode() in (d / "environ").read_bytes().split(b"\0"):
                found.append(int(d.name))
        except OSError:              # gone meanwhile, or another user's
            pass
    return found


class Bench(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pd")
        self.addCleanup(tmp.cleanup)
        self.fake = Path(tmp.name)
        self.addCleanup(self.sweep)               # before the directory is removed
        self.bin = self.fake / "bin"
        self.bin.mkdir()
        for name, text in {"ssh": SSH, "hex": HEX, "kitty": TERMINAL, "myterm": TERMINAL, "myed": EDITOR,
                           "systemctl": SYSTEMCTL}.items():
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.run_dir = self.fake / "run"
        self.run_dir.mkdir()
        self.sockets = []
        self.display("wayland-7")
        self.vars = {"FAKE": str(self.fake), "FAKE_SHELL": SHELLS[0], "HOME": str(self.fake),
                     "PATH": f"{self.bin}:{os.environ['PATH']}", "XDG_RUNTIME_DIR": str(self.run_dir)}
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(self.vars)
        for name in list(os.environ):             # the watcher and the stand-ins inherit this
            if name in ("WAYLAND_DISPLAY", "DISPLAY") or name.lower().endswith("_proxy"):
                del os.environ[name]
        self.addCleanup(lambda: [s.close() for s in self.sockets])

    def sweep(self):
        """End every process of this test, in whatever session or group (ssh and the terminal
        get their own), and wait until none is left. All of them inherit this test's FAKE."""
        end = time.time() + 10
        while left := marked_processes(f"FAKE={self.fake}"):
            if time.time() > end:
                self.fail(f"processes outlived the test: {left}")
            for pid in left:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.02)

    def display(self, name):
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(self.run_dir / name))
        self.sockets.append(s)

    def set(self, name, value):
        (self.fake / name).write_text(value)

    def log(self, name, wait=5.0):
        end = time.time() + wait
        while not (self.fake / name).exists() and time.time() < end:
            time.sleep(0.05)
        return (self.fake / name).read_text() if (self.fake / name).exists() else ""

    def calls(self):
        """The argument vectors the stand-in ssh was run with."""
        return [row.split("\0")[:-1] for row in self.log("ssh.log", 0).split("\n") if row]


class DirectRouteTests(Bench):
    def setUp(self):
        super().setUp()
        self.root = self.fake / "it's a \\paper $(x)"       # hostile, but a legal directory name
        (self.root / "sections").mkdir(parents=True)
        (self.root / "sections" / "a.tex").write_text("one\ntwo\nthree\n")

    def desktop(self, **kw):
        d = dd.DirectDesktop(self.root, "desk", server_host="server", **kw)
        self.addCleanup(self.finish, d)           # before the stand-ins leave PATH
        return d

    def finish(self, d):
        while not d.jobs.empty():
            d.jobs.get_nowait()
            d.jobs.task_done()
        d.jobs.join()

    def wait(self, d, rid, states=("listening", "done", "no-speech", "cancelled", "error"), seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            s = d.state()
            if s.get("id") == rid and s["state"] in states:
                return s
            time.sleep(0.02)
        self.fail(f"no answer for {rid}: {d.state()}")

    def act(self, d, action):
        return self.wait(d, d.dictate({"action": action})["id"])

    # ---- settings
    def test_plugin_is_the_default_and_direct_needs_a_host(self):
        self.assertIsNone(dd.from_environment(self.root, {}))
        self.assertIsNone(dd.from_environment(self.root, {"PREVIEW_DESKTOP_ROUTE": "Plugin", "PREVIEW_DESKTOP_HOST": "desk"}))
        for env in ({"PREVIEW_DESKTOP_ROUTE": "direct"}, {"PREVIEW_DESKTOP_ROUTE": "both"},
                    {"PREVIEW_DESKTOP_ROUTE": "direct", "PREVIEW_DESKTOP_HOST": "-oProxyCommand=x"},
                    {"PREVIEW_DESKTOP_ROUTE": "direct", "PREVIEW_DESKTOP_HOST": "desk;id"},
                    {"PREVIEW_DESKTOP_ROUTE": "direct", "PREVIEW_DESKTOP_HOST": "desk", "PREVIEW_SERVER_HOST": "a b"}):
            with self.assertRaises(ValueError, msg=env):
                dd.from_environment(self.root, env)
        d = dd.from_environment(self.root, {"PREVIEW_DESKTOP_ROUTE": "direct", "PREVIEW_DESKTOP_HOST": "me@desk",
                                            "PREVIEW_DESKTOP_TERMINAL": "gnome-terminal --"})
        self.assertEqual((d.host, d.hex, d.terminal), ("me@desk", "hex", ["gnome-terminal", "--"]))

    # ---- quoting
    def test_quoting_survives_every_login_shell(self):
        show = [sys.executable, "-c", "import json, sys; print(json.dumps(sys.argv[1:]))"]
        inner = dd.command_line([*show, *NASTY])
        for shell in SHELLS:
            with self.subTest(shell=shell):
                out = subprocess.run([shell, "-c", inner], cwd=self.fake, capture_output=True, text=True, check=True).stdout
                self.assertEqual(json.loads(out), NASTY)
                # Twice: one shell on the desktop, one on the server.
                for second in SHELLS:
                    out = subprocess.run([shell, "-c", dd.command_line([second, "-c", inner])], cwd=self.fake,
                                         capture_output=True, text=True, check=True).stdout
                    self.assertEqual(json.loads(out), NASTY)
        self.assertFalse((self.fake / "pwned").exists())
        for bad in ("a\nb", "a\x1bb", "a\0b"):
            with self.assertRaises(dd.DesktopError):
                dd.quote(bad)

    # ---- dictation
    def test_dictation_states_in_each_login_shell(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                os.environ["FAKE_SHELL"] = shell
                (self.fake / "hex.log").unlink(missing_ok=True)
                d = self.desktop()
                self.assertEqual(self.act(d, "start")["state"], "listening")
                done = self.act(d, "stop")
                self.assertEqual((done["state"], done["text"]), ("done", "why is $x$ 'quadratic'?"))
                self.assertEqual(self.act(d, "cancel")["state"], "cancelled")
                self.assertEqual(self.log("hex.log").splitlines(),
                                 ["dictation start", "dictation stop --print", "dictation cancel"])
        self.assertIn("BatchMode=yes", self.calls()[0])

    def test_dictation_failures_are_reported(self):
        d = self.desktop()
        self.set("hexmode", "silent")
        self.assertEqual(self.act(d, "stop")["state"], "no-speech")
        for mode, text in (("down", "not running on desk"), ("refuse", "no microphone")):
            self.set("hexmode", mode)
            s = self.act(d, "start")
            self.assertEqual(s["state"], "error")
            self.assertIn(text, s["error"])
        self.set("mode", "unreachable")
        self.assertIn("could not reach desk: ssh: connect to host desk", self.act(d, "start")["error"])
        self.set("mode", "")
        self.assertIn("not found on the desktop", self.act(self.desktop(hex_program="nohex"), "start")["error"])
        os.environ["PATH"] = "/nonexistent"
        self.assertIn("could not run ssh", self.act(d, "start")["error"])

    def test_only_the_three_actions_reach_the_desktop(self):
        d = self.desktop()
        for bad in ("toggle", "start; id", "", None, ["start"], {"a": 1}, 3):
            self.assertIn("error", d.dictate({"action": bad}))
        self.assertIn("error", d.dictate({}))
        time.sleep(0.2)
        self.assertEqual(self.calls(), [])

    def test_a_start_that_timed_out_is_cancelled(self):
        self.set("hexmode", "slow")
        d = self.desktop()
        d.SECONDS = {**d.SECONDS, "start": 1}
        s = self.act(d, "start")
        self.assertEqual((s["state"], s["error"]), ("error", "no answer in time"))
        end = time.time() + 5
        while "dictation cancel" not in self.log("hex.log") and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.log("hex.log").splitlines(), ["dictation start", "dictation cancel"])

    def test_a_dead_connection_is_bounded_and_does_not_block(self):
        self.set("mode", "hang")
        d = self.desktop()
        d.SECONDS, d.GRACE, d.START_EXPIRES = {**d.SECONDS, "start": 0.5, "cancel": 0.5}, 0.5, 0.6
        t0 = time.time()
        first, late = d.dictate({"action": "start"}), d.dictate({"action": "start"})
        self.assertLess(time.time() - t0, 0.3)
        self.assertIn("desk did not answer in time", self.wait(d, first["id"])["error"])
        # The second start waited too long: it is dropped, never run late with nobody listening.
        self.assertIn("busy", self.wait(d, late["id"])["error"])
        self.assertLess(time.time() - t0, 6)
        self.assertEqual(sum("'start'" in c[-1] for c in self.calls()), 1)
        # The queue is bounded: six wait, and the worker may take one or two during the loop.
        results = [d.dictate({"action": "cancel"}) for _ in range(12)]
        refused = [r["error"] for r in results if "error" in r]
        self.assertGreaterEqual(len(refused), 4)
        self.assertTrue(all("busy" in e for e in refused), refused)

    # ---- Ctrl-click
    def test_open_runs_the_editor_through_both_login_shells(self):
        for shell in SHELLS:
            for terminal in ("", "myterm"):
                with self.subTest(shell=shell, terminal=terminal):
                    os.environ["FAKE_SHELL"] = shell
                    (self.fake / "editor.log").unlink(missing_ok=True)
                    self.desktop(terminal=terminal).open("sections/a.tex", 2, ["myed", "-c", "set nu | echo 'x'"])
                    real = str(self.root.resolve())
                    self.assertEqual(self.log("editor.log").splitlines(),
                                     [real, "-c", "set nu | echo 'x'", "+2", f"{real}/sections/a.tex"])
                    self.assertEqual(self.log("term.log").split(), ["wayland-7", str(self.run_dir)])
        outer, window = self.calls()[:2]
        self.assertIn("desk", outer)
        self.assertEqual(window[:5], ["-t", "-o", "ConnectTimeout=10", "server", window[4]])

    def test_open_finds_the_display_and_reports_a_missing_one(self):
        self.set("bin/systemctl", "#!/bin/bash\necho WAYLAND_DISPLAY=wayland-gone\n")
        self.desktop().open("sections/a.tex", 1, ["myed"])            # stale name: the live socket is used
        self.log("editor.log")
        self.assertEqual(self.log("term.log").split()[0], "wayland-7")
        (self.run_dir / "wayland-7").unlink()
        with self.assertRaisesRegex(dd.DesktopError, "no graphical session"):
            self.desktop().open("sections/a.tex", 1, ["myed"])

    def test_open_failures_are_reported(self):
        d = self.desktop()
        with self.assertRaisesRegex(dd.DesktopError, "editor was not found"):
            d.open("sections/a.tex", 1, ["no-such-editor"])
        with self.assertRaisesRegex(dd.DesktopError, "terminal noterm was not found"):
            self.desktop(terminal="noterm").open("sections/a.tex", 1, ["myed"])
        self.set("termmode", "broken")
        with self.assertRaisesRegex(dd.DesktopError, "failed to connect to display"):
            d.open("sections/a.tex", 1, ["myed"])
        self.set("mode", "unreachable")
        with self.assertRaisesRegex(dd.DesktopError, "could not reach desk"):
            d.open("sections/a.tex", 1, ["myed"])
        self.set("mode", "hang")
        d.SECONDS, d.GRACE = {**d.SECONDS, "open": 0.3}, 0.3
        with self.assertRaisesRegex(dd.DesktopError, "did not answer in time"):
            d.open("sections/a.tex", 1, ["myed"])
        with d.opening, self.assertRaisesRegex(dd.DesktopError, "still opening"):
            d.open("sections/a.tex", 1, ["myed"])

    def test_paths_and_lines_are_validated(self):
        outside = self.fake / "secret.tex"
        outside.write_text("x\n")
        (self.root / "link.tex").symlink_to(outside)
        (self.root / "dirlink").symlink_to(self.fake)
        (self.root / "inner.tex").symlink_to("sections/a.tex")
        (self.root / "notes.txt").write_text("x\n")
        (self.root / "loop.tex").symlink_to("loop.tex")
        odd = "$(touch pwned); 'q' `x`.tex"
        (self.root / odd).write_text("x\n")
        for bad in ("../secret.tex", "sections/../../secret.tex", str(outside), "link.tex", "dirlink/secret.tex", "loop.tex",
                    "notes.txt", "sections", "missing.tex", "", "a\0.tex", "sections/a.tex; id", None, 3):
            with self.assertRaises(dd.DesktopError, msg=bad):
                self.desktop().open(bad, 1, ["myed"])
        for bad in (0, -1, 4, "2", "2; id", 1.5, True, None):
            with self.assertRaises(dd.DesktopError, msg=bad):
                self.desktop().open("sections/a.tex", bad, ["myed"])
        self.assertEqual(self.calls(), [])                            # nothing refused reached ssh
        self.assertEqual(dd.source_file(self.root, "inner.tex", 3)[0], (self.root / "sections/a.tex").resolve())
        self.desktop().open(odd, 1, ["myed"])                         # a real file with shell syntax in its name
        self.assertTrue(self.log("editor.log").splitlines()[-1].endswith("/" + odd))
        self.assertFalse(list(self.fake.rglob("pwned")))

    # ---- who may ask
    def test_other_sites_and_rebound_names_are_refused(self):
        ok = lambda **h: dd.same_site(h, {"preview.example.org"}) == ""  # noqa: E731
        for host in ("127.0.0.1:8765", "[::1]:8765", "localhost:8765", "server:8765", "10.1.2.3:8765", "preview.example.org"):
            self.assertTrue(ok(Host=host), host)
            self.assertTrue(ok(Host=host, Origin=f"http://{host}"), host)
            for origin in ("https://evil.example", "null", "http://127.0.0.1:1", ""):
                self.assertFalse(ok(Host=host, Origin=origin), (host, origin))
        for host in ("evil.example:8765", "", "[bad"):
            self.assertFalse(ok(Host=host, Origin=f"http://{host}"), host)


class DirectServerTests(Bench):
    """watch.py itself, in direct mode, over HTTP."""

    def setUp(self):
        super().setUp()
        self.fixture = base.PreprintSiteTests(methodName="setUp")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        (self.root / "sec.tex").write_text("The stored elastic energy of the spring is quadratic\n"
                                           "in the stretch, with stiffness fixed by the material.\n")
        self.out = self.root / ".agent-runtime" / "preview"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE_", "PREVIEW_"))}
        self.env.update(PREPRINT_SITE_ROOT=str(self.root), OPENCODE_SERVER_URL="http://127.0.0.1:9",
                        OPENCODE_SERVER_PASSWORD="unused", PREVIEW_DESKTOP_ROUTE="direct", PREVIEW_DESKTOP_HOST="desk",
                        PREVIEW_SERVER_HOST="server", PREVIEW_EDITOR="myed")

    def serve(self):
        port = free_port()
        p = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), "--port", str(port)], cwd=self.root, env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(self.stop, p)
        self.url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                return self.get("/__state")
            except OSError:
                time.sleep(0.1)
        self.fail("watcher did not answer")

    def stop(self, p):
        """Stop the watcher's process group, then whatever it started elsewhere; the paper goes next."""
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        p.wait(timeout=10)
        self.sweep()

    def get(self, path):
        return json.load(DIRECT_HTTP.open(self.url + path, timeout=5))

    def post(self, path, payload, **headers):
        req = urllib.request.Request(self.url + path, method="POST", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", **headers})
        return json.load(DIRECT_HTTP.open(req, timeout=20))

    def test_direct_mode_acts_once_and_posts_nothing_for_the_plugins(self):
        self.assertEqual(self.serve()["desktop"], "direct")
        html = DIRECT_HTTP.open(self.url + "/", timeout=5).read().decode()
        self.assertIn('<script data-desktop="direct" src="/__preview/preview.js"', html)
        for action, state in (("start", "listening"), ("stop", "done"), ("cancel", "cancelled")):
            req = self.post("/__dictate", {"action": action})
            for _ in range(200):
                s = self.get("/__dictate")
                if s.get("id") == req["id"] and s["state"] == state:
                    break
                time.sleep(0.05)
            self.assertEqual((s["id"], s["state"]), (req["id"], state))
        o = self.post("/__open", {"before": "in the", "word": "stretch", "after": "with stiffness"})
        self.assertEqual((o["file"], o["line"], o["opened"]), ("sec.tex", 2, True))
        self.assertEqual(self.log("editor.log").splitlines()[1:], ["+2", str((self.root / "sec.tex").resolve())])
        self.assertFalse(self.post("/__open", {"word": "nowhere", "file": "../x.tex", "line": 1})["located"])
        self.assertEqual(len(self.calls()), 5)                       # three for Hex, two for the window
        for name in ("open-request.json", "dictate-request.json", "dictate-state.json"):
            self.assertFalse((self.out / name).exists(), name)

    def test_requests_from_elsewhere_are_refused_and_a_slow_desktop_blocks_nothing(self):
        self.serve()
        for path, payload in (("/__dictate", {"action": "start"}), ("/__open", {"word": "stretch"})):
            for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Content-Type": "text/plain"}):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.post(path, payload, **headers)
                self.assertEqual(e.exception.code, 403)
                e.exception.close()
        self.assertEqual(self.calls(), [])
        self.set("mode", "hang")
        self.post("/__dictate", {"action": "start"})
        t0 = time.time()
        self.get("/__state"), self.get("/__dictate")
        DIRECT_HTTP.open(self.url + "/", timeout=5).close()
        self.assertLess(time.time() - t0, 2)

    def test_plugin_mode_never_calls_ssh(self):
        self.env.pop("PREVIEW_DESKTOP_ROUTE")                        # the other settings alone change nothing
        self.assertNotIn("desktop", self.serve())
        d = self.post("/__dictate", {"action": "start"})
        self.assertEqual(set(d), {"id", "action", "epoch_ms"})
        o = self.post("/__open", {"before": "in the", "word": "stretch", "after": "with stiffness"})
        self.assertEqual(json.loads((self.out / "open-request.json").read_text()), o)
        self.assertEqual(json.loads((self.out / "dictate-request.json").read_text()), d)
        self.assertNotIn("data-desktop", DIRECT_HTTP.open(self.url + "/", timeout=5).read().decode())
        self.assertEqual(self.calls(), [])

    def test_a_bad_setting_stops_the_start_with_a_message(self):
        self.env.pop("PREVIEW_DESKTOP_HOST")
        res = subprocess.run([sys.executable, str(TOOLS / "watch.py")], cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 2)
        self.assertIn("PREVIEW_DESKTOP_HOST", res.stderr)


if __name__ == "__main__":
    unittest.main()
