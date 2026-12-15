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
            ignore=shutil.ignore_patterns(".git", ".agent-runtime", "__pycache__", "*.pyc"),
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

    def test_activation_copies_routed_skill(self) -> None:
        result = self.run_tool("activate", "codex", "verify a citation")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.paper / ".agents/skills/latex-citation-verifier/SKILL.md").is_file())
        self.assertFalse((self.paper / ".agents/skills/setup-moose-conda").exists())

    def test_activation_installs_named_skill_and_profile(self) -> None:
        result = self.run_tool(
            "activate", "codex", "--skill", "commit", "--profile", "manuscript"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.paper / ".agents/skills/commit/SKILL.md").is_file())
        self.assertTrue((self.paper / ".agents/skills/latex-derivation-auditor/SKILL.md").is_file())
        self.assertTrue((self.paper / ".agents/skills/latex-manuscript-request-router/SKILL.md").is_file())
        self.assertFalse((self.paper / ".agents/skills/setup-moose-conda").exists())

    def test_activation_rejects_unknown_skill_and_profile(self) -> None:
        missing_skill = self.run_tool("activate", "codex", "--skill", "no-such-skill")
        self.assertEqual(missing_skill.returncode, 2)
        self.assertIn("unknown skill", missing_skill.stderr)
        missing_profile = self.run_tool("activate", "codex", "--profile", "no-such-profile")
        self.assertEqual(missing_profile.returncode, 2)
        self.assertIn("unknown dependency profile", missing_profile.stderr)
        no_selection = self.run_tool("activate", "codex")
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
        script = self.paper / ".agent/shared/tools/sync_agent_workflows.py"
        def sync(*args):
            return subprocess.run(["python3", str(script), *args], cwd=self.paper, text=True, capture_output=True)
        self.assertEqual(sync("--check").returncode, 1)
        result = sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# Paper instructions", (self.paper / "AGENTS.md").read_text())
        self.assertEqual(sync("--check").returncode, 0)
        self.assertEqual(json.loads(sync().stdout)["updated"], [])
        altered = self.paper / ".agents/skills/scientific-authority-resolver/SKILL.md"
        altered.write_text("local changed copy")
        self.assertEqual(sync("--check").returncode, 1)
        self.assertEqual(sync().returncode, 0)
        backups = list((self.paper / ".agent-runtime/workflow-backups").rglob("SKILL.md"))
        self.assertTrue(any(x.read_text() == "local changed copy" for x in backups))
        self.assertEqual(sync("--check").returncode, 0)

    def test_sync_manages_preview_hooks_only_in_preprint_site_papers(self) -> None:
        script = self.paper / ".agent/shared/tools/sync_agent_workflows.py"
        settings = self.paper / ".claude/settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        own = {"type": "command", "command": "echo mine"}
        prototype = {"type": "command", "command": "python3 agent_local/tools/preview_ask_router.py --wait"}
        settings.write_text(json.dumps({"model": "x", "hooks": {"Stop": [{"hooks": [own, prototype]}]}}))
        def sync(*args):
            return subprocess.run(["python3", str(script), *args], cwd=self.paper, text=True, capture_output=True)
        # Not a preprint-site paper: the managed hooks are removed, the user's kept.
        self.assertEqual(sync().returncode, 0)
        data = json.loads(settings.read_text())
        self.assertEqual(data["hooks"], {"Stop": [{"hooks": [own]}]})
        self.assertEqual(data["model"], "x")
        # A preprint-site paper gets the preview hooks once.
        (self.paper / "site").mkdir(exist_ok=True)
        (self.paper / "site/site.json").write_text("{}")
        self.assertEqual(sync("--check").returncode, 1)
        self.assertEqual(sync().returncode, 0)
        hooks = json.loads(settings.read_text())["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"})
        stop = [h for g in hooks["Stop"] for h in g["hooks"]]
        self.assertEqual(stop[0], own)
        self.assertTrue(stop[1]["asyncRewake"] and "preprint_site/ask_router.py" in stop[1]["command"])
        self.assertEqual(sync("--check").returncode, 0)
        self.assertEqual(json.loads(sync().stdout)["updated"], [])
        settings.write_text("{broken")
        self.assertEqual(sync().returncode, 2)

    def test_sync_preserves_unrelated_skills_and_rejects_broken_bridges(self) -> None:
        script = self.paper / ".agent/shared/tools/sync_agent_workflows.py"
        unrelated = self.paper / ".agents/skills/private-tool/SKILL.md"
        unrelated.parent.mkdir(parents=True)
        unrelated.write_text("keep local tool")
        result = subprocess.run(["python3", str(script)], cwd=self.paper, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(unrelated.read_text(), "keep local tool")
        (self.paper / "CLAUDE.md").write_text("<!-- shared-research-workflow:start -->")
        result = subprocess.run(["python3", str(script)], cwd=self.paper, capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_sync_migrates_legacy_symlink_without_touching_its_source(self) -> None:
        original = self.paper / "old-skill"
        original.mkdir()
        (original / "SKILL.md").write_text("original local copy")
        dest = self.paper / ".codex/skills/scientific-authority-resolver"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(original)
        script = self.paper / ".agent/shared/tools/sync_agent_workflows.py"
        result = subprocess.run(["python3", str(script)], cwd=self.paper, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(dest.is_symlink())
        self.assertEqual((original / "SKILL.md").read_text(), "original local copy")


if __name__ == "__main__":
    unittest.main()
