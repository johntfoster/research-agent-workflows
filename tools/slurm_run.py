#!/usr/bin/env python3
"""Stage and record Slurm jobs; use from the source Git checkout."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys

from research_project import read, relative

ENV = {
    "scratch_root": "RESEARCH_SLURM_SCRATCH_ROOT",
    "local_partition": "RESEARCH_SLURM_LOCAL_PARTITION",
    "x86_partition": "RESEARCH_SLURM_X86_PARTITION",
}
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
EXCLUDES = (".git", "__pycache__", ".agent-runtime", ".pytest_cache",
            ".mypy_cache", ".ruff_cache", ".cache", ".venv", "build",
            "CMakeFiles", "CMakeCache.txt", "*.pyc")
ALIASES = dict(zip("JcntoeNA", ("job-name", "cpus-per-task", "ntasks",
                              "time", "output", "error", "nodes", "account")))
OPTIONS = set(ALIASES.values()) | {"mem", "array", "dependency", "constraint",
                                  "gres", "ntasks-per-node", "qos", "export",
                                  "mail-type", "mail-user", "nice", "signal"}


def validate_compute(value):
    if not isinstance(value, dict) or set(value) - ENV.keys():
        return ["expected an object with only " + ", ".join(ENV)]
    errors = []
    for key, val in value.items():
        if not isinstance(val, str) or not (
            (val.startswith("/") and not any(c in val for c in "\r\n\0"))
            if key == "scratch_root" else re.fullmatch(NAME, val)
        ):
            errors.append(f"{key}: invalid cluster setting")
    return errors


def cluster(repo, mode):
    needed = {"local_partition"} if mode == "local" else ENV.keys()
    cfg = {k: os.environ[v] for k, v in ENV.items() if v in os.environ}
    if needed - cfg.keys():
        user = Path.home() / ".config/research/cluster.json"
        project = repo / "research-project.yml"
        for path, key in [(user, None), (project, "compute")]:
            if not path.is_file():
                continue
            value = read(path)
            if key:
                value = value.get(key, {})
            if errors := validate_compute(value):
                raise ValueError(f"{path}: " + "; ".join(errors))
            cfg = value | cfg
            if not needed - cfg.keys():
                break
    if errors := validate_compute(cfg):
        raise ValueError("; ".join(errors))
    if missing := needed - cfg.keys():
        raise ValueError("cluster settings missing: " + ", ".join(sorted(missing)))
    if cfg.get("local_partition") == cfg.get("x86_partition"):
        raise ValueError("local and x86 partitions must differ")
    return cfg


# Variables a job must not inherit from the submitting agent: per-process egress
# proxies (they refuse connections from jobs and carry credentials) and the CA
# bundles that only make sense with them.
PROXY_VARS = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE",
              "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"}


def job_environment(environ=None):
    """Submission environment for sbatch: no SBATCH_* overrides, no agent proxies."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items()
            if not k.startswith("SBATCH_") and k.upper() not in PROXY_VARS}


def run(*args, capture=False, sbatch=False):
    # Inherited SBATCH_* options otherwise override script directives, and an
    # agent's egress-proxy variables would break network access inside the job.
    env = job_environment() if sbatch else None
    return subprocess.run(args, check=True, text=True, env=env,
                          stdout=subprocess.PIPE if capture else None).stdout


def options(tokens):
    parsed = {}
    it = iter(tokens)
    for token in it:
        if token.startswith("--"):
            name, sep, value = token[2:].partition("=")
            if not sep:
                value = next(it, "")
        elif token.startswith("-") and len(token) >= 2:
            name = ALIASES.get(token[1], token)
            value = token[2:] or next(it, "")
        else:
            raise ValueError(f"unexpected Slurm argument: {token}")
        if name not in OPTIONS or not value or value.startswith("-"):
            raise ValueError(f"unsupported Slurm option or missing value: {token}")
        parsed[name] = value
    return parsed


def resources(script, cli, x86):
    directives = []
    for line in script.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("#SBATCH "):
            directives.extend(shlex.split(stripped[8:], comments=True))
        elif stripped and not stripped.startswith("#"):
            break
    header = options(directives)
    required = {"job-name", "mem", "time", "output"}
    if required - header.keys() or not {"cpus-per-task", "ntasks"} & header.keys():
        raise ValueError("job script must declare -J, -c or -n, --mem, -t, and -o")
    effective = header | options(cli)
    if any("%j" not in Path(o).name for o in (header["output"], effective["output"])):
        raise ValueError("output filename must contain %j")
    if effective.get("nodes", "1") != "1":
        raise ValueError("only single-node jobs are supported")
    if "array" in effective and not re.search(r"%[1-9][0-9]*$", effective["array"]):
        raise ValueError("job arrays require a % concurrency cap")
    if x86:
        for key in ("output", "error"):
            if key in effective:
                path = Path(effective[key])
                if path.is_absolute() or ".." in path.parts or "%" in str(path.parent):
                    raise ValueError(f"x86 {key} must stay relative to the run directory")
    return effective


def submit(partition, directory, *args):
    output = run("sbatch", "--parsable", f"--partition={partition}",
                 f"--chdir={directory}", "--nodes=1", *args, capture=True, sbatch=True)
    job = output.strip().split(";")[0]
    if not re.fullmatch(r"[0-9]+", job):
        raise ValueError(f"unrecognized sbatch receipt: {output!r}; check the queue")
    return job


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("x") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    tmp.replace(path)


def unlinked(path):
    if path.resolve() != path:
        raise ValueError(f"symlinked path is not allowed: {path}")
    return path


def component(value):
    if not re.fullmatch(NAME, value):
        raise ValueError(f"invalid project/run identifier: {value!r}")
    return value


def scratch_root(cfg):
    root = Path(cfg["scratch_root"]).resolve(strict=True)
    if root == Path(root.anchor) or root.is_relative_to(Path.home().resolve()):
        raise ValueError("scratch must be a dedicated shared directory outside the home tree")
    return root


def x86_submit(repo, a, cfg, cli):
    project, rid = component(a.project), component(a.run_id)
    root = scratch_root(cfg)
    stage = unlinked(root / project / rid)
    local = unlinked(repo / ".agent-runtime/slurm" / rid)
    results = unlinked(repo / "results" / rid)
    job = relative(repo, a.job)
    job_path = job.relative_to(repo)
    resources(unlinked(job), cli, True)
    if any(p.exists() for p in (local, stage, results)):
        raise ValueError("run ID already exists in scratch, runtime manifests or results")
    includes = sorted({job_path.as_posix(), *(relative(repo, p).relative_to(repo).as_posix()
                                             for p in a.include)})
    for p in includes:
        unlinked(repo / p)
    if stage.is_relative_to(repo):
        raise ValueError("run directory cannot be inside the source repository")
    stage.mkdir(parents=True, mode=0o700)
    local.mkdir(parents=True)
    run("rsync", "-aR", "--safe-links", *[f"--exclude={p}" for p in (*EXCLUDES, *a.exclude)],
        "--", *(f"{repo}/./{p}" for p in includes), f"{stage}/")
    resources(unlinked(stage / job_path), cli, True)
    if (stage / "results").exists() or (stage / "results").is_symlink():
        raise ValueError("staged inputs cannot contain top-level results/")
    if any((stage / name).exists() or (stage / name).is_symlink() for name in ("run.json", "run.tmp")):
        raise ValueError("staged inputs cannot contain reserved run metadata paths")
    data = {"project": project, "run_id": rid, "repo": str(repo), "scratch": str(stage),
            "staged_paths": includes, "excludes": [*EXCLUDES, *a.exclude],
            "git_commit": run("git", "-C", str(repo), "rev-parse", "HEAD", capture=True).strip(),
            "created_at": now(), "job_id": None, "collect_job_id": None}

    def checkpoint():
        save(local / "run.json", data)
        save(stage / "run.json", data)

    results.parent.mkdir(exist_ok=True)
    results.mkdir()
    checkpoint()
    data["job_id"] = submit(cfg["x86_partition"], stage, *cli, str(stage / job_path))
    data["submitted_at"] = now()
    print(f"job_id={data['job_id']}", flush=True)
    checkpoint()
    # Never interpolate paths into shell text without quoting.
    copy = shlex.join(["rsync", "-a", "--safe-links", "--", f"{stage}/results/", f"{results}/"])
    data["collect_job_id"] = submit(
        cfg["local_partition"], stage, "-J", "collect-" + rid, "-c", "1",
        "--mem=1G", "-t", "30", "-o", "collect-%j.out",
        f"--dependency=afterok:{data['job_id']}", "--kill-on-invalid-dep=yes", f"--wrap={copy}")
    data["collect_submitted_at"] = now()
    print(f"collect_job_id={data['collect_job_id']}", flush=True)
    checkpoint()


def inventory(root):
    unlinked(root)
    entries = {}
    for path in root.rglob("*"):
        rel = str(path.relative_to(root))
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            entries[rel] = ("dir",)
        elif stat.S_ISREG(mode):
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            entries[rel] = ("file", digest.hexdigest())
        else:
            raise ValueError(f"results contain a link or special file: {path}")
    return entries


def accounting(ids, fields):
    return run("sacct", "-n", "-P", "-X", "-j", ",".join(ids),
               "-o", fields, capture=True)


def inspect_run(repo, a):
    rid = component(a.run)
    path = unlinked(repo / ".agent-runtime/slurm" / rid / "run.json")
    data = read(path)
    if data["repo"] != str(repo) or data["run_id"] != rid:
        raise ValueError("manifest does not belong to this checkout/run")
    ids = [data[k] for k in ("job_id", "collect_job_id") if data[k]]
    if any(not re.fullmatch(r"[0-9]+", j) for j in ids):
        raise ValueError("invalid job ID in manifest")
    if a.action == "status":
        print(json.dumps(data, indent=2))
        if ids:
            print(accounting(ids, "JobID,JobName,State,MaxRSS,Elapsed"), end="")
        return
    stage = unlinked(scratch_root(cluster(repo, "x86")) / component(data["project"]) / rid)
    if str(stage) != data["scratch"] or read(unlinked(stage / "run.json")) != data:
        raise ValueError("scratch and checkout manifests disagree")
    if len(ids) != 2 or [ids[1], "COMPLETED"] not in [
        row.rstrip("|").split("|") for row in accounting(ids, "JobID,State").splitlines()
    ]:
        raise ValueError("collection has not completed successfully")
    source = inventory(stage / "results")
    if (not any(v[0] == "file" for v in source.values()) or
            source != inventory(repo / "results" / rid)):
        raise ValueError("results are missing, empty or differ; preserving scratch")
    shutil.rmtree(stage)
    data["cleaned_at"] = now()
    save(path, data)
    print(f"Verified collected checksums and removed {stage}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    x86 = modes.add_parser("x86").add_subparsers(dest="action", required=True)
    x = x86.add_parser("submit")
    x.add_argument("--project", required=True)
    x.add_argument("--run-id", required=True)
    x.add_argument("--include", nargs="+", required=True)
    x.add_argument("--exclude", action="append", default=[])
    for action in ("status", "cleanup"):
        x86.add_parser(action).add_argument("run")
    local = modes.add_parser("local").add_subparsers(dest="action", required=True)
    local.add_parser("submit").add_argument("--job", required=True)
    x.add_argument("--job", required=True)
    args = list(sys.argv[1:] if argv is None else argv)
    cli = []
    if "--" in args:
        split = args.index("--")
        args, cli = args[:split], args[split + 1:]
    a, trailing = parser.parse_known_args(args)
    cli = trailing + cli
    try:
        if cli and a.action != "submit":
            raise ValueError("Slurm arguments are only accepted for submit")
        repo = Path(run("git", "rev-parse", "--show-toplevel", capture=True).strip()).resolve()
        if a.action != "submit":
            inspect_run(repo, a)
        elif a.mode == "local":
            job = relative(repo, a.job)
            resources(job, cli, False)
            print(f"job_id={submit(cluster(repo, 'local')['local_partition'], repo, *cli, str(job))}")
        else:
            x86_submit(repo, a, cluster(repo, "x86"), cli)
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"slurm_run: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
