import json
from pathlib import Path
import shutil
import subprocess
import sys

import jsonschema
import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "tools"))
import slurm_run as slurm

HEADER = """#!/bin/sh
#SBATCH -J fixture
#SBATCH -c2
#SBATCH --mem=256M
#SBATCH -t 5
#SBATCH -o batch-%j.out
"""


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    repo = tmp_path / "checkout"
    repo.mkdir()
    scratch = tmp_path / "shared"
    scratch.mkdir()
    (repo / "job.sh").write_text(HEADER + "echo ok\n")
    (repo / "inputs").mkdir()
    (repo / "inputs/data").write_text("input\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=fixture",
                    "-c", "user.email=fixture@example.invalid", "commit",
                    "-qm", "fixture", "--allow-empty"], check=True)
    monkeypatch.chdir(repo)
    for key, value in zip(slurm.ENV.values(), (str(scratch), "native", "remote")):
        monkeypatch.setenv(key, value)
    actual_run = slurm.run
    calls = []

    def stub(*args, **kwargs):
        if args[0] == "git":
            return actual_run(*args, **kwargs)
        calls.append(args)
        if args[0] == "rsync":
            dest = Path(args[-1])
            for source in args[args.index("--") + 1:-1]:
                _, relative = source.split("/./", 1)
                path = Path(source)
                target = dest / relative
                if path.is_dir():
                    shutil.copytree(path, target)
                else:
                    shutil.copyfile(path, target)
        if args[0] == "sbatch":
            return "702\n" if any("afterok:" in arg for arg in args) else "701;fixture\n"
        if args[0] == "sacct":
            return "701|COMPLETED\n702|COMPLETED\n"
        return None

    monkeypatch.setattr(slurm, "run", stub)
    return repo, scratch, calls


SUBMIT = ["x86", "submit", "--project", "case", "--run-id", "trial",
          "--include", "inputs", "--exclude", "*.tmp", "--job", "job.sh"]


def test_stage_collect_status_and_cleanup(checkout, capsys):
    repo, scratch, calls = checkout
    assert slurm.main([*SUBMIT, "--", "--account=fixture"]) == 0
    stage = scratch / "case/trial"
    assert (stage / "inputs/data").read_text() == "input\n"
    for item in (*slurm.EXCLUDES, "*.tmp"):
        assert f"--exclude={item}" in calls[0]
    assert f"--chdir={stage}" in calls[1]
    assert "--partition=remote" in calls[1]
    assert "--account=fixture" in calls[1]
    assert "--dependency=afterok:701" in calls[2]
    assert "--partition=native" in calls[2]
    assert any(str(repo / "results/trial") in arg for arg in calls[2] if arg.startswith("--wrap="))
    assert slurm.main(["x86", "status", "trial"]) == 0
    assert "collect_job_id=702" in capsys.readouterr().out
    manifest = repo / ".agent-runtime/slurm/trial/run.json"
    assert json.loads(manifest.read_text()) == json.loads((stage / "run.json").read_text())
    (stage / "results").mkdir()
    (stage / "results/answer").write_text("expected")
    collected = repo / "results/trial/answer"
    assert slurm.main(["x86", "cleanup", "trial"]) == 1
    collected.write_text("tampered")
    assert slurm.main(["x86", "cleanup", "trial"]) == 1
    assert stage.is_dir()
    collected.write_text("expected")
    assert slurm.main(["x86", "cleanup", "trial"]) == 0
    assert not stage.exists()
    assert "cleaned_at" in json.loads(manifest.read_text())


@pytest.mark.parametrize("invalid", [
    ["--chdir=/elsewhere"], ["--partition=other"], ["--wrap=echo"],
    ["--nodes=2"], ["--array=0-10"], ["--output=outside.log"],
    ["--output=../outside-%j.log"],
])
def test_disallowed_x86_overrides(checkout, invalid):
    assert slurm.main([*SUBMIT, "--", *invalid]) == 1
    assert checkout[2] == []


def test_local_and_missing_requirements(checkout):
    repo, _, calls = checkout
    (repo / "job.sh").write_text(HEADER.replace("#SBATCH --mem=256M\n", ""))
    command = ["local", "submit", "--job", "job.sh"]
    assert slurm.main(command) == 1
    assert not calls
    assert slurm.main([*command, "--mem=256M"]) == 1
    (repo / "job.sh").write_text(HEADER)
    assert slurm.main([*command, "--mem=512M"]) == 0
    assert "--partition=native" in calls[0]


def test_config_precedence_and_schema(checkout, tmp_path, monkeypatch):
    repo, _, _ = checkout
    home = tmp_path / "home"
    user = home / ".config/research/cluster.json"
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps({"local_partition": "user"}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv(slurm.ENV["local_partition"])
    monkeypatch.delenv(slurm.ENV["scratch_root"])
    manifest = {"scratch_root": "/example/shared", "local_partition": "project",
                "x86_partition": "project-remote"}
    (repo / "research-project.yml").write_text(json.dumps({"compute": manifest}))
    assert slurm.cluster(repo, "x86") == manifest | {
        "local_partition": "user", "x86_partition": "remote"}
    schema = json.loads((CORE / "config/research-project.schema.json").read_text())
    jsonschema.validate(manifest, schema["properties"]["compute"])
    invalid = {"scratch_root": "relative"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, schema["properties"]["compute"])
    assert slurm.validate_compute(invalid)


def test_job_environment_drops_agent_proxies_and_sbatch_overrides():
    env = slurm.job_environment({
        "PATH": "/usr/bin", "HOME": "/h", "HTTPS_PROXY": "http://u:p@127.0.0.1:1",
        "http_proxy": "http://127.0.0.1:1", "SSL_CERT_FILE": "/x/trust.pem",
        "CURL_CA_BUNDLE": "/x/trust.pem", "SBATCH_PARTITION": "other"})
    assert env == {"PATH": "/usr/bin", "HOME": "/h"}
