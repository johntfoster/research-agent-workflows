"""research-site.yml: the opt-in manuscript PDF build (v0.14.1)."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest

import yaml

CORE = Path(__file__).resolve().parents[1]
WF = CORE / ".github/workflows/research-site.yml"

FAKE_DOCKER = """#!/bin/sh
# Stub: record the argv; for `run`, emulate latexmk writing <outdir>/<stem>.pdf.
echo "$@" >> "$DOCKER_LOG"
[ "$1" = run ] || exit 0
[ -n "$FAIL" ] && { echo "! LaTeX Error: boom"; exit 12; }
for a in "$@"; do
  case "$a" in -outdir=*) out=${a#-outdir=};; *.tex) tex=$a;; esac
done
mkdir -p "$out" && printf '%%PDF-1.5 stub' > "$out/$(basename "$tex" .tex).pdf"
"""


class SiteWorkflow(unittest.TestCase):
    def setUp(self):
        self.wf = yaml.load(WF.read_text(), Loader=yaml.BaseLoader)
        self.inputs = self.wf["on"]["workflow_call"]["inputs"]
        self.steps = self.wf["jobs"]["build"]["steps"]
        self.pdf = next(s for s in self.steps if s.get("name", "").startswith("Build manuscript PDF"))

    def test_opt_in_and_digest_pinned(self):
        self.assertEqual(self.inputs["build-pdf"]["default"], "false")
        self.assertEqual(self.pdf["if"], "inputs.build-pdf")
        self.assertRegex(self.inputs["texlive-image"]["default"], r"^texlive/texlive@sha256:[0-9a-f]{64}$")

    def test_pdf_built_before_site_and_links(self):
        names = [s.get("name") or s.get("run") or s.get("uses") for s in self.steps]
        i = names.index(self.pdf["name"])
        self.assertLess(i, names.index("Build site using an argv list"))
        self.assertLess(i, next(n for n, x in enumerate(names) if "links" in x))

    def run_step(self, root, fail=False):
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "docker").write_text(FAKE_DOCKER)
        (bindir / "docker").chmod(0o755)
        (bindir / "python").symlink_to(subprocess.run(["sh", "-c", "command -v python3"],
                                                      capture_output=True, text=True).stdout.strip())
        env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", DOCKER_LOG=str(root / "docker.log"),
                   TEXLIVE_IMAGE=self.inputs["texlive-image"]["default"], FAIL="1" if fail else "")
        return subprocess.run(["bash", "-c", self.pdf["run"]], cwd=root, env=env, capture_output=True, text=True)

    def project(self, d, manuscript="paper/main.tex", rc=None):
        root = Path(d)
        (root / "paper").mkdir()
        (root / "paper/main.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}\n")
        (root / "research-project.yml").write_text(json.dumps({"authority": {"manuscript": manuscript}}))
        if rc is not None:
            (root / ".latexmkrc").write_text(rc)
        return root

    def test_pdf_lands_where_build_site_reads_it(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.project(d, rc="$out_dir = 'paper/build';\n")
            r = self.run_step(root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / "site/manuscript/main.pdf").read_bytes().startswith(b"%PDF"))
            run = [l for l in (root / "docker.log").read_text().splitlines() if l.startswith("run")][0]
            self.assertIn("--network none", run)
            self.assertIn(" -pdf ", run)
            self.assertTrue(run.endswith("paper/main.tex"))

    def test_rc_pdf_mode_is_honoured(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.project(d, rc="$pdf_mode = 4;\n")
            r = self.run_step(root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            run = [l for l in (root / "docker.log").read_text().splitlines() if l.startswith("run")][0]
            self.assertNotIn(" -pdf ", run)

    def test_latex_failure_fails_clearly(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.project(d)
            r = self.run_step(root, fail=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("::error file=paper/main.tex::latexmk failed", r.stdout)
            self.assertIn("boom", r.stdout)
            self.assertFalse((root / "site/manuscript/main.pdf").exists())

    def test_escaping_manuscript_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.project(d, manuscript="../x.tex")
            r = self.run_step(root)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not a repository-relative .tex file", r.stderr)


if __name__ == "__main__":
    unittest.main()
