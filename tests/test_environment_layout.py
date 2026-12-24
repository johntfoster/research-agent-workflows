"""The managed CI workflow template and the shared content-layout checker (v0.13.0)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import yaml

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "tools"))
import bootstrap_project  # noqa: E402
import check_layout  # noqa: E402
import install_devcontainer  # noqa: E402
import research_project  # noqa: E402

WORKFLOW = ".github/workflows/environment.yml"


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def repo(tmp: str, files: dict[str, str], layout: dict | None = None) -> Path:
    root = Path(tmp) / "paper"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    manifest = {"id": "paper"} if layout is None else {"id": "paper", "layout": layout}
    files = {"README.md": "# Paper\n", "research-project.yml": json.dumps(manifest), **files}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    return root


class WorkflowTemplateTests(unittest.TestCase):
    def setUp(self):
        self.text = (CORE / "templates/workflows/environment.yml").read_text()
        self.workflow = yaml.load(self.text, Loader=yaml.BaseLoader)

    def test_actions_and_cli_are_pinned(self):
        actions = re.findall(r"uses:\s+(\S+)", self.text)
        self.assertTrue(actions)
        for action in actions:
            self.assertRegex(action, r"@[a-f0-9]{40}$")
        self.assertRegex(self.workflow["env"]["DEVCONTAINER_CLI"], r"^@devcontainers/cli@\d+\.\d+\.\d+$")

    def test_named_read_only_and_never_publishes(self):
        self.assertEqual(self.workflow["name"], "Tested computational environment")
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.workflow["jobs"]["devcontainer"])
        for forbidden in ("ghcr.io", "packages: write", "docker push", "build-push-action"):
            self.assertNotIn(forbidden, self.text)

    def test_runs_shared_checks_and_project_hook_inside_the_container(self):
        for command in ("sync_agent_workflows.py --check", "install_devcontainer.py --check",
                        "agentctl check", "agentctl layout --check", "bash scripts/ci-tests.sh",
                        "git diff --quiet"):
            self.assertIn(command, self.text)
        runs = [s.get("run", "") for s in self.workflow["jobs"]["devcontainer"]["steps"]]
        self.assertTrue(any("up --workspace-folder ." in r for r in runs))
        self.assertTrue(all("exec --workspace-folder ." in r for r in runs if "--check" in r))


class InstallTests(unittest.TestCase):
    def test_install_check_and_force_manage_the_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "paper"
            root.mkdir()
            created = install_devcontainer.install(root, check=False, force=False)["created"]
            self.assertIn(WORKFLOW, created)
            self.assertEqual((root / WORKFLOW).read_text(),
                             (CORE / "templates/workflows/environment.yml").read_text())
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["differs"], [])
            (root / WORKFLOW).write_text("name: edited\n")
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["differs"], [WORKFLOW])
            (root / WORKFLOW).unlink()
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["missing"], [WORKFLOW])
            install_devcontainer.install(root, check=False, force=True)
            self.assertIn("Tested computational environment", (root / WORKFLOW).read_text())

    def test_unmanaged_container_keeps_only_the_workflow_managed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "paper"
            (root / ".devcontainer").mkdir(parents=True)
            own = '{"image": "ghcr.io/example/moose:1"}\n'
            (root / ".devcontainer/devcontainer.json").write_text(own)
            (root / "research-project.yml").write_text(json.dumps(
                {"id": "paper", "devcontainer": {"managed": False, "reason": "prebuilt MOOSE image"}}))
            report = install_devcontainer.install(root, check=True, force=False)
            self.assertEqual(report["missing"], [WORKFLOW])
            self.assertEqual(report["differs"], [])
            created = install_devcontainer.install(root, check=False, force=True)["created"]
            self.assertEqual(created, [WORKFLOW])
            self.assertEqual((root / ".devcontainer/devcontainer.json").read_text(), own)
            for absent in (".devcontainer/Dockerfile", "scripts/setup-env.sh", "environment.yml"):
                self.assertFalse((root / absent).exists(), absent)
            (root / WORKFLOW).write_text("name: edited\n")
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["differs"], [WORKFLOW])

    def test_devcontainer_block_is_validated(self):
        v = install_devcontainer.validate_devcontainer
        self.assertEqual(v({"managed": False, "reason": "own image"}), [])
        self.assertEqual(v({"managed": True}), [])
        self.assertTrue(v({"managed": False}))
        self.assertTrue(v({"managed": "no", "reason": "x"}))
        self.assertTrue(v({"managed": False, "reason": "x", "extra": 1}))
        self.assertTrue(v([]))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "research-project.yml").write_text(json.dumps({"id": "p", "devcontainer": {"managed": False}}))
            with self.assertRaises(ValueError):
                install_devcontainer.install(root, check=True, force=False)
        schema = json.loads((CORE / "config/research-project.schema.json").read_text())
        block = schema["properties"]["devcontainer"]
        self.assertFalse(block["additionalProperties"])
        self.assertEqual(block["then"]["required"], ["reason"])

    def test_bootstrap_writes_workflow_and_scaffold_conforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = bootstrap_project.create(Path(tmp) / "new", "new", "https://github.com/example/new",
                                            "ab" * 20, "New")
            self.assertTrue((dest / WORKFLOW).is_file())
            site = json.loads((dest / "site" / "site.json").read_text())
            self.assertEqual((site["repository"], site["macros_tex"], site["exact_line_breaks"]),
                             ("https://github.com/example/new", "defs.tex", True))
            for f in ("site/data/equation-anchors.json", "site/data/derivation-checks.json", "SITE_GOAL.md"):
                self.assertTrue((dest / f).is_file(), f)
            report = check_layout.check(dest)
            self.assertEqual(check_layout.findings(report), 0, report)


class LayoutCheckerTests(unittest.TestCase):
    def test_reports_unknown_agent_only_and_uncited(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = repo(tmp, {
                "paper/main.tex": "Earlier runs are kept in \\texttt{validation/failed/}.\n",
                "validation/provenance.yml": json.dumps({"artifacts": ["validation/cited.json"]}),
                "validation/cited.json": "{}", "validation/orphan.json": "{}",
                "validation/failed/old.json": "{}", "validation/scripts/run.py": "",
                "validation/history/a.json": "{}", "reviews/r1.md": "", "tasks/todo.md": "",
                "NOTES.md": "", "src/model.py": "",
            })
            report = check_layout.check(root)
            self.assertEqual(report["unknown_top_level"], ["NOTES.md", "reviews", "tasks"])
            self.assertEqual(report["agent_only_tracked"],
                             ["reviews/r1.md", "tasks/todo.md", "validation/history/a.json"])
            self.assertEqual(report["uncited_validation"], ["validation/orphan.json"])

    def test_project_allowances(self):
        layout = {"code": ["rkpm"], "allow": {"VISION.md": "scientific claim", "gone.txt": "stale"},
                  "validation_allow": {"validation/study_*.json": "dated study kept for its drivers"}}
        with tempfile.TemporaryDirectory() as tmp:
            root = repo(tmp, {"rkpm/core.py": "", "VISION.md": "", "validation/study_1.json": "{}"}, layout)
            report = check_layout.check(root)
            self.assertEqual(report["unknown_top_level"], [])
            self.assertEqual(report["uncited_validation"], [])
            self.assertEqual(report["unused_allowances"], ["gone.txt"])

    def test_invalid_layout_is_rejected(self):
        for bad in ({"allow": {"x": ""}}, {"code": ["a/b"]}, {"extra": 1}, []):
            self.assertTrue(check_layout.validate_layout(bad), bad)
        with tempfile.TemporaryDirectory() as tmp:
            root = repo(tmp, {}, {"allow": {"x": ""}})
            with self.assertRaises(ValueError):
                check_layout.check(root)
        manifest = {"schema_version": 1, "id": "p", "repository": "https://github.com/e/p",
                    "default_branch": "main", "status": "active",
                    "authority": {"instructions": "AGENTS.md", "profile": "agent-profile.json", "manuscript": "main.tex"},
                    "workflow": {"repository": "https://github.com/e/c", "path": ".agent/shared", "revision": "ab" * 20},
                    "maintenance": {"manuscript_edits": False, "protected_paths": ["*.tex"]},
                    "publication": {}, "verification": {k: "not-run" for k in research_project.CATEGORIES},
                    "next_milestone": "x", "layout": {"code": ["a/b"]}}
        self.assertIn("layout: code must be a list of top-level directory names", research_project.validate(manifest))

    def test_agentctl_layout_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = repo(tmp, {"tasks/todo.md": ""})
            agentctl = [sys.executable, str(CORE / "tools/agentctl"), "layout"]
            self.assertEqual(subprocess.run(agentctl, cwd=root, capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(agentctl + ["--check"], cwd=root, capture_output=True).returncode, 1)
            git(root, "rm", "-q", "--cached", "tasks/todo.md")
            (root / "tasks/todo.md").unlink()
            done = subprocess.run(agentctl + ["--check"], cwd=root, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout)


class DocumentationTests(unittest.TestCase):
    def test_layout_document_lists_every_standard_entry(self):
        text = (CORE / "LAYOUT.md").read_text()
        for name in [*check_layout.CONTENT_DIRS, *check_layout.INFRASTRUCTURE]:
            self.assertIn(f"`{name}", text, name)
        for path in check_layout.AGENT_ONLY:
            self.assertIn(f"`{path}`", text, path)
        for doc in ("README.md", "AGENTS.shared.md", "skills/paper-repository-bootstrapper/SKILL.md"):
            self.assertIn("LAYOUT.md", (CORE / doc).read_text(), doc)


if __name__ == "__main__":
    unittest.main()
