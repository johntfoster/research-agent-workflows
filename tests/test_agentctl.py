from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


CORE = Path(__file__).resolve().parents[1]


class AgentctlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.paper = Path(self.tempdir.name) / "paper"
        self.paper.mkdir()
        subprocess.run(["git", "init", "-q", str(self.paper)], check=True)
        (self.paper / "AGENTS.md").write_text("# Paper instructions\n", encoding="utf-8")
        (self.paper / ".agent").mkdir()
        shutil.copytree(
            CORE,
            self.paper / ".agent" / "shared",
            ignore=shutil.ignore_patterns(".git", ".agent-runtime", ".openclaw", "__pycache__", "*.pyc"),
        )
        (self.paper / "tools").mkdir()
        (self.paper / "tools" / "agentctl").symlink_to("../.agent/shared/tools/agentctl")
        (self.paper / "agent-profile.json").write_text(
            (CORE / "agent-profile.json").read_text(encoding="utf-8"), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_tool(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.paper / "tools" / "agentctl"), *args],
            cwd=self.paper,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_discovers_paper_root(self) -> None:
        result = self.run_tool("root")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()), self.paper)

    def test_lists_shared_skills_with_origin(self) -> None:
        result = self.run_tool("skills", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout)
        self.assertGreaterEqual(len(values), 16)
        self.assertTrue(all(item["origin"] == "shared" for item in values))

    def test_routes_only_relevant_skill_set(self) -> None:
        result = self.run_tool("route", "audit this manuscript derivation", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["profiles"], ["manuscript"])
        self.assertEqual([item["name"] for item in value["skills"]], ["latex-manuscript-request-router"])

    def test_new_shared_route_without_copying_consumer_profile(self) -> None:
        path = self.paper / "agent-profile.json"
        manifest = json.loads(path.read_text())
        manifest["routes"] = []
        path.write_text(json.dumps(manifest))
        result = self.run_tool("route", "engineering review", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([x["name"] for x in json.loads(result.stdout)["skills"]], ["foster-engineering-reviewer"])

    def test_local_route_keeps_authority(self) -> None:
        path = self.paper / "agent-profile.json"
        manifest = json.loads(path.read_text())
        manifest["routes"] = [{"any": ["engineering review"], "skills": ["commit"], "profiles": []}]
        path.write_text(json.dumps(manifest))
        result = self.run_tool("route", "engineering review", "--json")
        self.assertEqual([x["name"] for x in json.loads(result.stdout)["skills"]], ["commit"])

    def test_local_skill_cannot_shadow_shared_skill(self) -> None:
        local = self.paper / "agent_local" / "skills" / "commit"
        local.mkdir(parents=True)
        (local / "SKILL.md").write_text("---\nname: commit\ndescription: local\n---\n", encoding="utf-8")
        result = self.run_tool("skills")
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate skill", result.stderr)

    def test_activation_selects_without_copying_for_opencode(self) -> None:
        result = self.run_tool("activate", "opencode", "verify a citation", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertIn("latex-citation-verifier", value["skills"])
        self.assertIn("in place", value["target"])
        for legacy in (".agents", ".claude", ".opencode", ".github"):
            self.assertFalse((self.paper / legacy).exists(), legacy)
        # The harness may be omitted.
        result = self.run_tool("activate", "verify a citation", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["harness"], "opencode")

    def test_activation_copies_named_skill_and_profile_to_explicit_target(self) -> None:
        result = self.run_tool(
            "activate", "--skill", "commit", "--profile", "manuscript", "--target", ".agent-runtime/skills"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.paper / ".agent-runtime/skills"
        self.assertTrue((target / "commit/SKILL.md").is_file())
        self.assertTrue((target / "latex-derivation-auditor/SKILL.md").is_file())
        self.assertFalse((target / "setup-moose-conda").exists())

    def test_activation_rejects_dropped_harness_unknown_skill_and_profile(self) -> None:
        for harness in ("claude", "codex", "copilot"):
            dropped = self.run_tool("activate", harness, "verify a citation")
            self.assertEqual(dropped.returncode, 2)
            self.assertIn("no longer supported", dropped.stderr)
        missing_skill = self.run_tool("activate", "opencode", "--skill", "no-such-skill")
        self.assertEqual(missing_skill.returncode, 2)
        self.assertIn("unknown skill", missing_skill.stderr)
        missing_profile = self.run_tool("activate", "opencode", "--profile", "no-such-profile")
        self.assertEqual(missing_profile.returncode, 2)
        self.assertIn("unknown dependency profile", missing_profile.stderr)
        no_selection = self.run_tool("activate", "opencode")
        self.assertEqual(no_selection.returncode, 2)
        self.assertIn("provide a query", no_selection.stderr)

    def test_commit_helper_resolves_compatibility_symlink(self) -> None:
        compatibility = self.paper / "agent_environment" / "skills" / "commit"
        compatibility.parent.mkdir(parents=True)
        compatibility.symlink_to("../../.agent/shared/skills/commit")
        helper = compatibility / "scripts" / "commit.sh"
        result = subprocess.run(
            [str(helper)], cwd=self.paper, text=True, capture_output=True, check=False
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)
        self.assertNotIn("agent_environment/tools", result.stderr)

    def test_moose_helper_discovers_consumer_root(self) -> None:
        helper = (
            self.paper
            / ".agent/shared/skills/setup-moose-conda/scripts/moose_conda_env.sh"
        )
        result = subprocess.run(
            [str(helper), "root"],
            cwd=self.paper,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()), self.paper)

    def test_collaboration_routes_and_uniform_sync(self) -> None:
        for query, expected in [
            ("resolve authority before resuming", "scientific-authority-resolver"),
            ("author correction regression", "author-correction-regression-guard"),
            ("numerical troubleshooting", "hypothesis-driven-numerical-troubleshooting"),
            ("review churn", "review-cycle-convergence-controller"),
        ]:
            result = self.run_tool("route", query, "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["skills"][0]["name"], expected)
        self.assertEqual(self.sync("--check").returncode, 1)
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# Paper instructions", (self.paper / "AGENTS.md").read_text())
        self.assertEqual(self.sync("--check").returncode, 0)

    def sync(self, *args: str) -> subprocess.CompletedProcess[str]:
        script = self.paper / ".agent/shared/tools/sync_agent_workflows.py"
        return subprocess.run(["python3", str(script), *args], cwd=self.paper, text=True, capture_output=True)

    def test_sync_writes_opencode_config_and_no_copies(self) -> None:
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(sorted(report["updated"]), ["AGENTS.md", "opencode.json"])
        config = json.loads((self.paper / "opencode.json").read_text())
        self.assertEqual(config["skills"], [".agent/shared/skills", "agent_local/skills"])
        self.assertEqual(config["instructions"], [".agent/shared/AGENTS.shared.md"])
        self.assertNotIn("plugins", config)
        for legacy in ("CLAUDE.md", "GEMINI.md", ".github", ".claude", ".agents", ".codex", ".opencode"):
            self.assertFalse((self.paper / legacy).exists(), legacy)
        self.assertEqual(json.loads(self.sync().stdout)["updated"], [])
        self.assertEqual(self.run_tool("check").returncode, 0, self.run_tool("check").stdout)

    def test_sync_merges_existing_opencode_config(self) -> None:
        (self.paper / "opencode.json").write_text(json.dumps(
            {"model": "x/y", "skills": ["extra/skills", "agent_local/skills"], "instructions": ["NOTES.md"],
             "plugins": ["opencode-acme-plugin", "./.agent/shared/opencode-plugins/tex-source-open"]}))
        self.assertEqual(self.sync().returncode, 0)
        config = json.loads((self.paper / "opencode.json").read_text())
        self.assertEqual(config["model"], "x/y")
        self.assertEqual(config["skills"], [".agent/shared/skills", "agent_local/skills", "extra/skills"])
        self.assertEqual(config["instructions"], [".agent/shared/AGENTS.shared.md", "NOTES.md"])
        self.assertEqual(config["plugins"], ["opencode-acme-plugin"])      # the retired entry is dropped
        (self.paper / "opencode.json").write_text('{ // comment\n}')
        result = self.sync()
        self.assertEqual(result.returncode, 2)
        self.assertIn("not plain JSON", result.stderr)

    def test_sync_rejects_local_shadow_by_frontmatter_name(self) -> None:
        local = self.paper / "agent_local/skills/my-commit"
        local.mkdir(parents=True)
        (local / "SKILL.md").write_text("---\nname: commit\ndescription: local\n---\n")
        result = self.sync()
        self.assertEqual(result.returncode, 2)
        self.assertIn("shadows shared skill: commit", result.stderr)

    def test_legacy_profile_harnesses_are_deprecated_not_fatal(self) -> None:
        manifest = json.loads((self.paper / "agent-profile.json").read_text())
        manifest["harnesses"] = {"claude": {"skills_dir": ".claude/skills"},
                                 "opencode": {"skills_dir": ".opencode/skills"}}
        (self.paper / "agent-profile.json").write_text(json.dumps(manifest))
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("claude" in n and "deprecated" in n for n in json.loads(result.stdout)["notes"]))
        manifest["harnesses"] = {"vim": {}}
        (self.paper / "agent-profile.json").write_text(json.dumps(manifest))
        self.assertEqual(self.sync().returncode, 2)

    def test_check_reports_and_prune_removes_only_generated_legacy(self) -> None:
        shared = self.paper / ".agent/shared"
        # Give the copied shared core a history with an older version of one skill.
        skill = shared / "skills/commit/SKILL.md"
        current = skill.read_text()
        subprocess.run(["git", "init", "-q", str(shared)], check=True)
        git = ["git", "-C", str(shared), "-c", "user.email=t@t", "-c", "user.name=t"]
        skill.write_text("---\nname: commit\ndescription: old\n---\nold body\n")
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "old"], check=True)
        skill.write_text(current)
        subprocess.run([*git, "commit", "-qam", "new"], check=True)
        self.assertEqual(self.sync().returncode, 0)
        # Generated: an older pinned copy, a current copy, a symlink, a bridge file, the hooks.
        old = self.paper / ".claude/skills/commit"
        shutil.copytree(shared / "skills/commit", old)
        (old / "SKILL.md").write_text("---\nname: commit\ndescription: old\n---\nold body\n")
        shutil.copytree(shared / "skills/latex-build", self.paper / ".opencode/skills/latex-build")
        (self.paper / ".agents/skills").mkdir(parents=True)
        (self.paper / ".agents/skills/latex-build").symlink_to("../../.opencode/skills/latex-build")
        (self.paper / "CLAUDE.md").write_text(
            (self.paper / "AGENTS.md").read_text().replace("# Paper instructions\n", ""))
        own = {"type": "command", "command": "echo mine"}
        managed = {"type": "command", "command": "python3 x/.agent/shared/tools/preprint_site/ask_router.py --wait"}
        (self.paper / ".claude/settings.json").write_text(json.dumps(
            {"model": "m", "hooks": {"Stop": [{"hooks": [own, managed]}], "SessionEnd": [{"hooks": [managed]}]}}))
        # Manual: a hand-edited copy and a bridge file with the user's own text.
        edited = self.paper / ".github/skills/commit"
        edited.mkdir(parents=True)
        (edited / "SKILL.md").write_text("hand edited")
        (self.paper / "GEMINI.md").write_text("my own notes\n")
        check = self.sync("--check")
        self.assertEqual(check.returncode, 1)
        kinds = {i["path"]: i["kind"] for i in json.loads(check.stdout)["legacy"]}
        self.assertEqual(kinds[".claude/skills/commit"], "generated")
        self.assertEqual(kinds[".opencode/skills/latex-build"], "generated")
        self.assertEqual(kinds[".agents/skills/latex-build"], "generated")
        self.assertEqual(kinds["CLAUDE.md"], "generated")
        self.assertEqual(kinds[".claude/settings.json"], "generated")
        self.assertEqual(kinds[".github/skills/commit"], "manual")
        self.assertEqual(kinds["GEMINI.md"], "manual")
        failures = self.run_tool("check", "--json")
        self.assertEqual(failures.returncode, 1)
        self.assertTrue(any("duplicates skill 'commit'" in f for f in json.loads(failures.stdout)["failures"]))
        result = self.sync("--prune-legacy")
        self.assertEqual(result.returncode, 0, result.stderr)
        for gone in (".claude/skills", ".opencode", ".agents", "CLAUDE.md"):
            self.assertFalse((self.paper / gone).exists(), gone)
        self.assertEqual(json.loads((self.paper / ".claude/settings.json").read_text()),
                         {"model": "m", "hooks": {"Stop": [{"hooks": [own]}]}})
        self.assertEqual((edited / "SKILL.md").read_text(), "hand edited")
        self.assertEqual((self.paper / "GEMINI.md").read_text(), "my own notes\n")
        backups = self.paper / ".agent-runtime/workflow-backups/pre-0.12"
        self.assertTrue((backups / ".claude/skills/commit/SKILL.md").is_file())
        remaining = {i["path"] for i in json.loads(self.sync("--check").stdout)["legacy"]}
        self.assertEqual(remaining, {".github/skills/commit", "GEMINI.md"})

    def test_sync_rejects_broken_agents_bridge(self) -> None:
        (self.paper / "AGENTS.md").write_text("<!-- shared-research-workflow:start -->")
        self.assertEqual(self.sync().returncode, 2)


if __name__ == "__main__":
    unittest.main()
