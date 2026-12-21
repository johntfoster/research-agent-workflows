"""Tests for the preview's Marked view (review_diff.py, watch.py --baseline); TeX is not needed
except where noted (latexdiff)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import test_preprint_site as base

TOOLS = base.TOOLS
CORE = TOOLS.parents[1]


class ReviewDiffTests(unittest.TestCase):
    def setUp(self):
        self.fixture = base.PreprintSiteTests(methodName="setUp")
        self.fixture.setUp()
        self.root = r = self.fixture.root
        cfg = json.loads((r / "site" / "site.json").read_text())
        cfg["input_macros"] = {"secinput": "parts/"}
        (r / "site" / "site.json").write_text(json.dumps(cfg))
        (r / "parts").mkdir()
        (r / "main.tex").write_text("\\documentclass{article}\n\\input{defs}\n\\begin{document}\n"
                                    "\\secinput{intro}\n\\end{document}\n")
        (r / "defs.tex").write_text("\\newcommand{\\W}{W}\n")
        (r / "parts" / "intro.tex").write_text(
            "The stored energy is quadratic. % a remark\n\n"
            "\\begin{equation} W = k x^2 \\label{eq:energy} \\end{equation}\n")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "v1")
        self.git("tag", "submitted")
        (r / "parts" / "intro.tex").write_text(
            "The stored elastic energy is quadratic in the stretch.\n\n"
            "\\begin{equation} W = \\tfrac12 k x^2 \\label{eq:energy} \\end{equation}\n\n"
            "A new closing paragraph.\n")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("OPENCODE_")}
        self.env.update(PREPRINT_SITE_ROOT=str(r), OPENCODE_SERVER_URL="http://127.0.0.1:9")

    def tearDown(self):
        self.fixture.tearDown()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def py(self, code: str) -> str:
        res = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(TOOLS)!r})\n" + code],
                             cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_flatten_reads_baseline_from_git_and_follows_input_macros(self):
        out = json.loads(self.py(
            "import review_diff as r, json\n"
            "ref = r.resolve_ref(r.ROOT, 'submitted')\n"
            "print(json.dumps([r.flatten(r.reader_git(r.ROOT, ref), 'main.tex'),"
            " r.flatten(r.reader_worktree(r.ROOT), 'main.tex')]))"))
        old, new = out
        self.assertIn("The stored energy is quadratic.", old)
        self.assertNotIn("a remark", old)                 # comments dropped
        self.assertIn("\\input{defs}", old)               # the macros file stays an input
        self.assertIn("A new closing paragraph.", new)
        self.assertNotIn("\\secinput", new)

    def test_unknown_baseline_is_reported(self):
        res = subprocess.run([sys.executable, str(TOOLS / "review_diff.py"), "--baseline", "nope",
                              "--output", str(self.root / "o")], cwd=self.root, env=self.env,
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not a commit", res.stderr)

    @unittest.skipUnless(shutil.which("latexdiff"), "latexdiff not installed")
    def test_latexdiff_marks_changes_without_citation_markup(self):
        out = json.loads(self.py(
            "import review_diff as r, json, pathlib\n"
            "ref = r.resolve_ref(r.ROOT, 'submitted')\n"
            "w = pathlib.Path('w'); w.mkdir()\n"
            "(w/'old.tex').write_text(r.flatten(r.reader_git(r.ROOT, ref), 'main.tex'))\n"
            "(w/'new.tex').write_text(r.flatten(r.reader_worktree(r.ROOT), 'main.tex'))\n"
            "d = r.latexdiff(w/'old.tex', w/'new.tex', ['--math-markup=whole'])\n"
            "print(json.dumps({'counts': r.count_changes(r.split_doc(d)[1]), 'diff': d}))"))
        self.assertGreaterEqual(out["counts"]["added"], 2)
        self.assertGreaterEqual(out["counts"]["deleted"], 1)
        self.assertIn("\\DIFadd{", out["diff"])
        self.assertIn("\\label{eq:energy}", out["diff"])

    @unittest.skipUnless(shutil.which("latexdiff"), "latexdiff not installed")
    def test_display_that_only_gained_its_number_marks_the_number_alone(self):
        doc = "\\documentclass{article}\n\\usepackage{amsmath}\n\\begin{document}\nText.\n%s\nEnd.\n\\end{document}\n"
        old = doc % ("\\[ a=b. \\]\n"
                     "\\begin{align}\n p&=\\frac13 q, \\notag\\\\[2pt]\n r&=s. \\label{eq:r}\n\\end{align}\n"
                     "\\begin{equation}\n c=d. \\label{eq:old}\n\\end{equation}\n"
                     "\\begin{equation*}\n e=f.\n\\end{equation*}\n")
        new = doc % ("\\begin{equation}\n a=b. \\label{eq:ab}\n\\end{equation}\n"
                     "\\begin{align}\n p&=\\frac{1}{3} q, \\label{eq:p}\\\\[2pt]\n r&=s. \\label{eq:r}\n\\end{align}\n"
                     "\\begin{equation}\n c=d. \\label{eq:new}\n\\end{equation}\n"
                     "\\begin{equation}\n e=g. \\label{eq:eg}\n\\end{equation}\n")
        (self.root / "w").mkdir()
        (self.root / "w" / "old.tex").write_text(old)
        (self.root / "w" / "new.tex").write_text(new)
        out = json.loads(self.py(
            "import review_diff as r, json, pathlib\n"
            "w = pathlib.Path('w')\n"
            "d = r.latexdiff(w/'old.tex', w/'new.tex', ['--math-markup=whole'])\n"
            "c, n, l = r.collapse_number_only(d, (w/'old.tex').read_text())\n"
            "print(json.dumps({'diff': c, 'numbered': n, 'relabelled': l}))"))
        d = out["diff"]
        self.assertEqual((out["numbered"], out["relabelled"]), (2, 1))
        self.assertIn("\\DIFnumbegin{1}\\begin{equation}\n a=b.", d)       # unmarked formula
        self.assertIn("\\DIFnumbegin{1}\\begin{align}", d)                 # only row 1 is new
        self.assertEqual(d.split("\\begin{document}")[1].count("\\DIFnumrow"), 2)
        self.assertIn("\\label{eq:new}", d)                                # relabel: plain
        self.assertNotIn("\\DIFdel{c=d", d)
        self.assertIn("\\DIFadd{e=g", d)                                   # a real change stays
        self.assertIn("\\providecommand{\\DIFnumbegin}", d)
        html = ('<p>x <span class="difmark" data-dif="num-begin" data-rows="1"></span></p>'
                '<div class="eqblock" id="eq:ab">\\begin {equation} a \\tag {1}\\end {equation}</div>'
                '<p class="cont"><span class="difmark" data-dif="num-end"></span>y</p>')
        tagged = json.loads(self.py(f"import review_diff as r, json\nprint(json.dumps(r.number_hunks({html!r})))"))
        self.assertEqual([(h["kind"], h["eq"]) for h in tagged[1]], [("num", "eq:ab")])
        self.assertIn('data-rows="1" data-hunk="0"', tagged[0])

    def test_paragraph_fallback_marks_whole_paragraphs_and_drops_deleted_labels(self):
        d = self.py(
            "import review_diff as r\n"
            "old = '\\\\documentclass{article}\\n\\\\begin{document}\\nKept.\\n\\nGone \\\\label{sec:x}.\\n\\\\end{document}\\n'\n"
            "new = '\\\\documentclass{article}\\n\\\\begin{document}\\nKept.\\n\\nFresh.\\n\\\\end{document}\\n'\n"
            "print(r.paragraph_diff(old, new))")
        self.assertIn("\\DIFdelbegin Gone .", d)
        self.assertIn("\\DIFaddbegin Fresh.", d)
        self.assertNotIn("sec:x", d)
        self.assertEqual(d.count("\\begin{document}"), 1)

    def test_html_postprocessing_of_deleted_displays(self):
        body = ('<p>x <span class="difmark" data-dif="del-begin"></span>\\begin {displaymath} \\DIFdel {a} '
                '\\label {eq:a}\\end {displaymath}<span class="difmark" data-dif="del-end"></span>'
                '<div class="eqblock" id="eq:a">\\begin {equation} b \\label {eq:a}\\end {equation}</div></p>')
        out = self.py(f"import review_diff as r\nprint(r.display_blocks({body!r}))")
        self.assertEqual(out.count("\\label {eq:a}"), 1)            # only the current version
        self.assertIn('<div class="eqblock">\\[', out)              # deleted display is a block
        self.assertNotIn("displaymath", out)

    def test_baseline_from_cli_manifest_or_none(self):
        code = "import watch\nprint(repr(watch.review_baseline({})))"
        self.assertEqual(self.py(code.format("None")).strip(), "''")
        (self.root / "research-project.yml").write_text(json.dumps({"review": {"baseline": "submitted"}}))
        self.assertEqual(self.py(code.format("None")).strip(), "'submitted'")
        self.assertEqual(self.py(code.format("'v2'")).strip(), "'v2'")
        self.assertEqual(self.py(code.format("''")).strip(), "''")     # --baseline '' turns it off

    def test_ask_from_marked_view_is_located_in_clean_sources(self):
        q = json.loads(self.py(
            "import watch, json\n"
            "q = watch.record_question(watch.ROOT / 'pv', {'text': 'The stored elastic energy is quadratic in the stretch',"
            " 'view': 'marked'})\nprint(json.dumps(q))"))
        self.assertEqual(q["view"], "marked")
        self.assertEqual(q["source"]["file"], "parts/intro.tex")
        self.assertEqual(q["source"]["lines"], [1, 1])

    def test_manifest_review_field_is_validated(self):
        sys.path.insert(0, str(CORE / "tools"))
        import research_project
        schema = json.loads((CORE / "config" / "research-project.schema.json").read_text())
        self.assertIn("review", schema["properties"])
        m = {"schema_version": 1, "id": "p", "repository": "https://github.com/x/p", "default_branch": "main",
             "status": "active", "authority": {}, "workflow": {}, "maintenance": {}, "publication": {},
             "verification": {}, "next_milestone": ""}
        ok = research_project.validate({**m, "review": {"baseline": "v1.0-submitted"}})
        self.assertFalse([e for e in ok if e.startswith("review")])
        bad = research_project.validate({**m, "review": {"baseline": "a b", "x": 1}})
        self.assertTrue([e for e in bad if e.startswith("review")])
        bad = research_project.validate({**m, "review": {"baseline": "--output=x"}})
        self.assertTrue([e for e in bad if e.startswith("review")])
        bad = research_project.validate({**m, "review": {"baseline": "v1", "annotations": "notes/a.json"}})
        self.assertTrue([e for e in bad if e.startswith("review.annotations")])
        ok = research_project.validate({**m, "review": {"baseline": "v1", "annotations": ".agent-runtime/a.json"}})
        self.assertFalse([e for e in ok if e.startswith("review")])

    def test_public_site_never_contains_review_material(self):
        """Review mode on, a private sidecar with reviewer text and a marked render present:
        the public build still shows only the clean manuscript."""
        r = self.root
        secret = "CONFIDENTIAL-REVIEWER-TEXT the derivation in section 2 is unclear"
        side = r / ".agent-runtime" / "review" / "annotations.json"
        side.parent.mkdir(parents=True)
        side.write_text(json.dumps({"schema": "preview-review-annotations/1", "points": [
            {"id": "A1", "reviewer": "Reviewer A", "request": secret, "labels": ["eq:energy"]}]}))
        (r / "research-project.yml").write_text(json.dumps(
            {"review": {"baseline": "submitted", "annotations": ".agent-runtime/review/annotations.json"}}))
        marked = r / ".agent-runtime" / "preview" / "marked" / "manuscript"
        shutil.copytree(r / "site" / "manuscript", marked)
        (marked / "diff.pdf").write_bytes(b"%PDF-1.4\n")
        (marked / "body.html").write_text('<span class="difmark" data-dif="add-begin" data-hunk="0"></span>'
                                          '<span class="diffadd">new</span>')
        (r / ".agent-runtime" / "preview" / "marked" / "annotations.json").write_text(json.dumps({"x": secret}))
        out = r / "public"
        res = subprocess.run([sys.executable, str(TOOLS / "build_site.py"), "--output", str(out)],
                             cwd=r, env=self.env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        names = [p.name for p in out.rglob("*")]
        for banned in ("diff.pdf", "annotations.json", "review.json", "preview.js", "preview.css"):
            self.assertNotIn(banned, names)
        for p in out.rglob("*"):
            if p.is_file() and p.suffix in (".html", ".js", ".json", ".css"):
                text = p.read_text(errors="replace")
                for banned in (secret, "CONFIDENTIAL", "difmark", "diffadd", "diffdel", "preview-review",
                               "/marked/", "data-hunk", "__review", "__marked", "submitted"):
                    self.assertNotIn(banned, text, f"{banned!r} in {p.relative_to(out)}")
        # A marked render can never be published by mistake.
        res = subprocess.run([sys.executable, str(TOOLS / "build_site.py"), "--manuscript", str(marked),
                              "--output", str(r / "public2")], cwd=r, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("marked review copy", res.stderr)
        self.assertFalse((r / "public2" / "manuscript" / "diff.pdf").exists())

    def test_annotations_match_by_label_hierarchy_and_entries_override(self):
        body = ('<h3 class="sectionHead">1 A<span class="lbl" id="sec:a"></span></h3>'
                '<p>x <span class="difmark" data-dif="add-begin"></span>new words'
                '<span class="difmark" data-dif="add-end"></span></p>'
                '<h4 class="subsectionHead">1.1 B<span class="lbl" id="sec:b"></span></h4>'
                '<p><span class="difmark" data-dif="del-begin"></span>old<span class="difmark" data-dif="del-end"></span>'
                '<span class="difmark" data-dif="add-begin"></span></p><div class="eqblock" id="eq:energy">W</div>'
                '<p><span class="difmark" data-dif="add-end"></span>'
                '<span class="difmark" data-dif="add-begin"></span>stray sentence<span class="difmark" data-dif="add-end"></span>'
                '<span class="difmark" data-dif="add-begin"></span>exactly this one<span class="difmark" data-dif="add-end"></span></p>')
        side = {"points": [{"id": "A1", "labels": ["sec:a"]}, {"id": "B2", "labels": ["eq:energy", "sec:a"]}],
                "entries": [{"text": "Exactly  this", "points": ["A1"], "note": "why"}]}
        out = json.loads(self.py(
            "import review_diff as r, json\n"
            f"b, h = r.number_hunks({body!r})\n"
            f"print(json.dumps({{'body': b, 'res': r.resolve(h, {side!r})}}))"))
        hunks = out["res"]["hunks"]
        self.assertEqual(len(hunks), 5)
        self.assertIn('data-hunk="0"', out["body"])
        self.assertEqual(hunks[0]["points"], ["A1", "B2"])        # section label (both points list it)
        self.assertEqual(hunks[1]["context"][0], "eq:energy")     # deletion before its new equation
        self.assertEqual(hunks[2]["points"], ["B2"])              # equation beats section
        self.assertEqual(hunks[3]["context"], ["sec:b", "sec:a"])
        self.assertEqual(hunks[3]["points"], ["A1", "B2"])        # subsection unmatched -> section
        self.assertEqual((hunks[4]["by"], hunks[4]["note"]), ("text", "why"))
        side["points"][0]["labels"] = []
        side["points"][1]["labels"] = ["eq:energy"]
        res = json.loads(self.py("import review_diff as r, json\n"
                                 f"b, h = r.number_hunks({body!r})\nprint(json.dumps(r.resolve(h, {side!r})))"))
        self.assertFalse(res["hunks"][3]["explained"])
        self.assertGreaterEqual(res["unexplained"], 1)
        side["entries"] += [{"label": "sec:none", "note": "stale"}, {"text": "e", "note": "too broad"}]
        side["points"].append({"id": "C9", "labels": []})
        cov = json.loads(self.py("import review_diff as r, json\n"
                                 f"b, h = r.number_hunks({body!r})\ns = {side!r}\n"
                                 "print(json.dumps(r.coverage(h, s, r.resolve(h, s))))"))
        self.assertEqual(cov["changes"], 5)
        self.assertEqual(cov["unused_entries"], ["sec:none"])
        self.assertEqual(cov["per_point"]["C9"], 0)
        self.assertTrue(all("text" in u for u in cov["unexplained"]))
        many = [{"n": i, "kind": "add", "eq": None, "sub": None, "sec": "sec:a", "text": f"the \\(H\\) {i}"}
                for i in range(5)]
        s2 = {"points": [], "entries": [{"text": "\\(h\\)", "note": "case-insensitive, so too broad"}]}
        cov2 = json.loads(self.py("import review_diff as r, json\n"
                                  f"h = {many!r}\ns = {s2!r}\nprint(json.dumps(r.coverage(h, s, r.resolve(h, s))))"))
        self.assertEqual(cov2["broad_text_entries"], [{"text": "\\(h\\)", "changes": 5}])

    def test_draft_sidecar_from_response_matrix(self):
        m = self.root / ".agent-runtime" / "m.json"
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text(json.dumps({"points": [{"id": "B4", "concern": "c", "response": "r",
                                             "labels": "['sec:a', 'eq:energy']"},
                                            {"id": "B-edit-1", "concern": "c"}, {"id": "Editor", "concern": "c"}]}))
        dest = self.root / ".agent-runtime" / "side.json"
        args = [sys.executable, str(TOOLS / "review_diff.py"), "--draft-from", str(m), "--annotations", str(dest)]
        self.assertEqual(subprocess.run(args, cwd=self.root, env=self.env, capture_output=True).returncode, 0)
        side = json.loads(dest.read_text())
        self.assertEqual(side["points"][0], {"id": "B4", "reviewer": "Reviewer B", "point": 4, "request": "c",
                                             "response": "r", "labels": ["sec:a", "eq:energy"]})
        self.assertEqual([(p["reviewer"], p["point"]) for p in side["points"][1:]],
                         [("Reviewer B", None), ("Editor", None)])
        self.assertNotEqual(subprocess.run(args, cwd=self.root, env=self.env, capture_output=True).returncode, 0)

    def test_annotation_config_stays_private(self):
        (self.root / "research-project.yml").write_text(json.dumps({"review": {"baseline": "x", "annotations": "notes.json"}}))
        self.assertEqual(self.py("import watch\nprint(watch.review_annotations(None))").strip(), "None")
        (self.root / "research-project.yml").write_text(json.dumps(
            {"review": {"baseline": "x", "annotations": ".agent-runtime/r/a.json"}}))
        self.assertTrue(self.py("import watch\nprint(watch.review_annotations(None))").strip().endswith(".agent-runtime/r/a.json"))

    def test_server_without_baseline_has_no_marked_view(self):
        port = base_port()
        p = subprocess.Popen([sys.executable, str(TOOLS / "watch.py"), "--port", str(port), "--dir",
                              str(self.root / "pv")], cwd=self.root, env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            state = wait_json(f"http://127.0.0.1:{port}/__state")
            self.assertEqual(state["baseline"], "")
            import urllib.request, urllib.error
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f"http://127.0.0.1:{port}/__marked.pdf", timeout=5)
            page = urllib.request.urlopen(f"http://127.0.0.1:{port}/marked/", timeout=5).read().decode()
            self.assertIn("no baseline is set", page)
            js = urllib.request.urlopen(f"http://127.0.0.1:{port}/__preview/preview.js", timeout=5).read().decode()
            self.assertIn("preview-review", js)
        finally:
            p.terminate()
            p.wait(timeout=10)


def base_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_json(url: str):
    import time
    import urllib.request
    for _ in range(100):
        try:
            return json.loads(urllib.request.urlopen(url, timeout=2).read())
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"{url} did not answer")


if __name__ == "__main__":
    unittest.main()
