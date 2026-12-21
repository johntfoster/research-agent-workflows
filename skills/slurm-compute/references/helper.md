# Slurm helper

Run from the source checkout on the submission host. Use
`python3 .agent/shared/tools/slurm_run.py` in a consumer checkout. It requires
Python 3.9+, Git, rsync and Slurm client utilities. Submit using repository-relative
paths. Put optional Slurm overrides last, after `--`:

```sh
python3 .agent/shared/tools/slurm_run.py local submit --job scripts/native.sh
python3 .agent/shared/tools/slurm_run.py x86 submit --project my-project --run-id run-001 \
  --include scripts/solve.sh inputs --exclude '*.tmp' --job scripts/solve.sh -- --account=my-account
python3 .agent/shared/tools/slurm_run.py x86 status run-001
python3 .agent/shared/tools/slurm_run.py x86 cleanup run-001
```

Job headers must declare the resources listed in the skill even if optional
command-line overrides change individual values. Only supported Slurm options are accepted; the helper owns
partition, working directory and submission mode. For advanced flags use the
documented Slurm pattern directly without changing the allocation policy.
Keep both stdout and stderr in the run directory for staged jobs.

The helper stages only the listed inputs and job script (excluding VCS internals,
runtime data and common caches). Do not stage the entire repository by default.
Arrange for x86 executables and environments to be available under shared
scratch; refer to them there explicitly. In the job script use the working
directory set by Slurm, not `$SLURM_SUBMIT_DIR`. Keep scientific outputs under
`results/` inside the run directory. Put neither a preexisting `results/` tree
nor run metadata among staged inputs. Jobs must produce regular files and
directories, not symlinks, in `results/`.

On success the dependent local job copies the result tree to
`results/<run-id>/` in the source checkout. Inspect those results before cleanup;
cleanup checks successful collection and compares both trees using SHA-256
before deleting scratch. Run checksum-heavy cleanup in a scheduled local job.
Use a unique run ID, even after cleanup. On failure
or partial submission, inspect the scratch logs and the checkout manifest at
`.agent-runtime/slurm/<run-id>/run.json`; inspect the queue before any retry.
The manifest records the source Git commit, not the contents of uncommitted
inputs; record local changes separately when required for reproducibility.

## Cluster settings

For each setting, precedence is environment, then `~/.config/research/cluster.json`,
then optional `compute` in the source checkout's `research-project.yml`
(the repository convention is JSON syntax). See `templates/cluster.example.json`.
Keep machine-specific settings in host configuration rather than committing them
to shared workflows. Environment overrides are
`RESEARCH_SLURM_SCRATCH_ROOT`, `RESEARCH_SLURM_LOCAL_PARTITION`, and
`RESEARCH_SLURM_X86_PARTITION`. Scratch must already exist and be mounted at the
same absolute path on all relevant nodes; do not put it in a sync service.
