"""OpenCode-only release surface: profile schema, devcontainer template, bootstrap output."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import jsonschema

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "tools"))
import bootstrap_project  # noqa: E402
import install_devcontainer  # noqa: E402

SCHEMA = json.loads((CORE / "config/project-profile.schema.json").read_text())


class ProfileSchemaTests(unittest.TestCase):
    def validate(self, harnesses: dict) -> None:
        profile = {**json.loads((CORE / "agent-profile.json").read_text()), "harnesses": harnesses}
        jsonschema.Draft202012Validator(SCHEMA).validate(profile)

    def test_shared_profile_declares_opencode_only(self):
        profile = json.loads((CORE / "agent-profile.json").read_text())
        self.assertEqual(profile["harnesses"], {"opencode": {}})
        jsonschema.Draft202012Validator(SCHEMA).validate(profile)

    def test_legacy_consumer_profiles_still_validate(self):
        self.validate({"claude": {"skills_dir": ".claude/skills"}, "codex": {"skills_dir": ".agents/skills"},
                       "copilot": {"skills_dir": ".github/skills"}, "codex-legacy": {"skills_dir": ".codex/skills"},
                       "opencode": {"skills_dir": ".opencode/skills"}})

    def test_unknown_harness_is_rejected(self):
        with self.assertRaises(jsonschema.ValidationError):
            self.validate({"vim": {}})


class DevcontainerTemplateTests(unittest.TestCase):
    def test_opencode_install_is_pinned_with_checksums(self):
        script = (CORE / "templates/devcontainer/install-opencode.sh").read_text()
        self.assertIn("version=${1:-2.6.5}", script)
        for target in ("linux-x64", "linux-arm64"):
            self.assertRegex(script, rf"\[2\.6\.5/{target}\]=[0-9a-f]{{128}}\n")
        self.assertIn("sha512sum -c", script)
        self.assertNotIn("| bash", script)                      # no piped remote installer
        docker = (CORE / "templates/devcontainer/Dockerfile").read_text()
        self.assertRegex(docker, r"FROM \S+@sha256:[0-9a-f]{64}")
        self.assertIn("ARG OPENCODE_VERSION=2.6.5", docker)
        self.assertIn("scripts/setup-env.sh", docker)

    def test_devcontainer_has_no_agent_extensions_or_default_provider(self):
        text = (CORE / "templates/devcontainer/devcontainer.json").read_text()
        config = json.loads(text)
        self.assertEqual(config["customizations"]["vscode"]["extensions"], [])
        self.assertNotRegex(text.lower(), r"latex-workshop|copilot|claude-code|codex")
        self.assertNotIn("containerEnv", config)                # no provider key or model baked in
        self.assertTrue(all("Optional" in v["description"] for v in config["secrets"].values()))
        for name in ("post-create.sh", "install-opencode.sh"):
            res = subprocess.run(["bash", "-n", str(CORE / "templates/devcontainer" / name)])
            self.assertEqual(res.returncode, 0)
        self.assertEqual(subprocess.run(["bash", "-n", str(CORE / "templates/env/setup-env.sh")]).returncode, 0)

    def test_install_check_and_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "paper"
            root.mkdir()
            (root / "environment.yml").write_text("name: mine\n")
            first = install_devcontainer.install(root, check=False, force=False)
            self.assertIn(".devcontainer/Dockerfile", first["created"])
            self.assertIn("scripts/setup-env.sh", first["created"])
            self.assertEqual((root / "environment.yml").read_text(), "name: mine\n")   # repository-owned
            self.assertEqual(json.loads((root / ".devcontainer/devcontainer.json").read_text())["name"], "paper")
            (root / "research-project.yml").write_text(json.dumps({"id": "paper"}))
            self.assertEqual(install_devcontainer.project_name(root), "paper")
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["differs"], [])
            (root / ".devcontainer/Dockerfile").write_text("FROM scratch\n")
            (root / "scripts/setup-env.sh").write_text("# my own\n")
            self.assertEqual(install_devcontainer.install(root, check=True, force=False)["differs"],
                             [".devcontainer/Dockerfile"])
            install_devcontainer.install(root, check=False, force=True)
            self.assertIn("pinned OpenCode", (root / ".devcontainer/Dockerfile").read_text())
            self.assertEqual((root / "scripts/setup-env.sh").read_text(), "# my own\n")


class BootstrapTests(unittest.TestCase):
    def test_scaffold_is_opencode_only_with_devcontainer(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = bootstrap_project.create(Path(tmp) / "new", "new", "https://github.com/example/new",
                                            "ab" * 20, "New")
            config = json.loads((dest / "opencode.json").read_text())
            self.assertEqual(config["skills"], [".agent/shared/skills", "agent_local/skills"])
            self.assertEqual(json.loads((dest / "agent-profile.json").read_text())["harnesses"], {"opencode": {}})
            for rel in (".devcontainer/Dockerfile", ".devcontainer/devcontainer.json",
                        ".devcontainer/install-opencode.sh", "scripts/setup-env.sh", "environment.yml"):
                self.assertTrue((dest / rel).is_file(), rel)
            for legacy in ("CLAUDE.md", "GEMINI.md", ".claude", ".github/copilot-instructions.md"):
                self.assertFalse((dest / legacy).exists(), legacy)


class NoLegacyHarnessTextTests(unittest.TestCase):
    def test_tracked_docs_do_not_route_through_removed_harnesses(self):
        pattern = re.compile(r"Simple Browser|install_vscode_extension|CLAUDE\.md|GEMINI\.md|copilot-instructions"
                             r"|asyncRewake|LaTeX Workshop")
        files = subprocess.run(["git", "-C", str(CORE), "ls-files", "skills", "README.md", "AGENTS.shared.md",
                                "templates", "tools"], capture_output=True, text=True, check=True).stdout.split()
        allowed = {"tools/sync_agent_workflows.py"}        # names the legacy files it removes
        hits = [f for f in files if f not in allowed and (CORE / f).is_file()
                and pattern.search((CORE / f).read_text(errors="replace"))]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
