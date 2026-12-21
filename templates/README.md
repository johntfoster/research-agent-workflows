# Consumer infrastructure

Use templates/hooks with a pinned shared submodule. The pre-commit entry point
enforces manuscript protection without generating disclosures; local hooks may
retain their legacy behavior outside explicitly frozen maintenance.

Reusable workflows under .github/workflows cover conformance and commit logs,
site build/link/deploy, immutable source packaging, and an explicit manuscript
build. The site workflow's opt-in `build-pdf: true` (v0.14.1) compiles the
manuscript with latexmk in a digest-pinned TeX Live container into
`site/manuscript/main.pdf`, for repositories that do not commit a PDF. Pin workflow references to the same released commit as the submodule.
The manuscript workflow is disabled by default and also rejects frozen manifests.
It is provided for future authorized work, not executed by this migration.

`tools/bootstrap_project.py` always installs `templates/workflows/pages.yml` as
`.github/workflows/pages.yml`, pinned to the same exact shared revision as the
submodule. Companion-site build and Pages deployment are therefore present in
every scaffolded repository by default; the owner still enables Pages for the
repository with build type "GitHub Actions".

`templates/devcontainer/` and `templates/env/` (v0.12.0) are installed by
`tools/install_devcontainer.py` and by the bootstrapper: a Dockerfile built from
the repository's own `environment.yml` (+ `conda-lock.yml`), `moose-stack.yml` and
`scripts/setup-env.sh`, plus OpenCode 2.6.5 from `@opencode/cli-linux-<arch>` with a
recorded sha512 (`install-opencode.sh`). The Dockerfile, `devcontainer.json`,
`post-create.sh` and `install-opencode.sh` are template-managed (`--check` reports
drift, `--force` refreshes them); `scripts/setup-env.sh`, `environment.yml` and
`.devcontainer/post-create.local.sh` belong to the repository once created.

`templates/workflows/environment.yml` (v0.13.0) is template-managed by
`tools/install_devcontainer.py` as `.github/workflows/environment.yml`. It builds
`.devcontainer` with the pinned devcontainer CLI and runs the shared checks, the
layout check (`LAYOUT.md`) and an optional repository-owned `scripts/ci-tests.sh`
inside the container. It has read-only permissions and publishes nothing.

A repository with its own container (for example a prebuilt numerical image) sets
`"devcontainer": {"managed": false, "reason": "..."}` in `research-project.yml`;
`install_devcontainer.py` then manages only `.github/workflows/environment.yml`,
which builds the repository's `.devcontainer` as it is.

The bootstrapper uses `templates/AGENTS.md` for paper authority and compute
guidance. For optional `research-project.yml` `compute` keys or host settings,
see `cluster.example.json` and the shared `slurm-compute` skill.
