# Standard content layout for paper repositories

A paper repository's `main` branch holds what a reader, reviewer or reproducer
needs: the manuscript, the code, the run configurations, the results the paper
cites with their provenance, the tests, the companion site and the submission
material. Agent working state (reviews, task lists, working notes) and runs the
paper does not cite stay out of `main`; they remain in git history.

`python3 .agent/shared/tools/agentctl layout` (or `tools/check_layout.py`)
reports deviations; `--check` exits 1 when anything is reported, and the managed
CI workflow `.github/workflows/environment.yml` runs it on every push.

## Content directories

| Entry | Purpose |
|---|---|
| `paper/` | Manuscript sources only: `main.tex`, sections, macro definitions, generated macros and tables. Build output goes to `paper/build/` (ignored). |
| `src/` | The project code. A project whose package has its own name (for example `rkpm/`) declares it in `layout.code` instead. |
| `experiments/` | Run configurations and drivers for the studies the paper reports. |
| `validation/` | Only the results the paper cites, each named by a provenance record (`validation/provenance.yml` or a file under `provenance/`) or cited by the paper, site, tests or code. `validation/scripts/` holds the drivers that produce them. A directory cited as a whole (for example a `validation/failed/` the manuscript mentions) covers its files. |
| `tests/` | Automated tests. |
| `site/` | Companion-website sources. |
| `submission/` | Journal submission material: cover letter, highlights, forms. |
| `figures/` | Figure sources and the generated figures the manuscript includes. |
| `examples/` | Runnable, user-facing examples. |
| `docs/` | User-facing documentation that the README, paper or site links to. Not working notes. |
| `scripts/` | Build and analysis scripts the Makefile or CI invoke. |
| `tools/` | Repository tooling: the `agentctl` link, packaging, provisioning. |
| `provenance/` | Execution-environment, AI-use and export records. |
| `references/` | Bibliography source material and source checks. |
| `data/` | Small input data the code reads. Large data belongs in a release asset or an archive with a DOI. |
| `licenses/` | Third-party license texts. |

## Infrastructure

Installed by `tools/bootstrap_project.py`, `tools/install_devcontainer.py` or
`tools/sync_agent_workflows.py`, and allowed everywhere:

| Entry | Purpose |
|---|---|
| `.agent` | Pinned shared-workflow submodule (`.agent/shared`). |
| `agent_local` | Project-specific skills (`agent_local/skills/`). |
| `.devcontainer` | Template-managed development container (`post-create.local.sh` is the project's own), or the project's own container when `research-project.yml` sets `"devcontainer": {"managed": false, "reason": ...}`. |
| `.github` | CI workflows: `environment.yml` (managed), `pages.yml`, project workflows. |
| `.githooks` | Versioned commit hooks. |
| `.gitignore`, `.gitattributes`, `.gitmodules` | Git configuration. |
| `.dockerignore` | Container build context. |
| `AGENTS.md` | The paper's authority for agents. |
| `agent-profile.json` | Routed skills and checks. |
| `research-project.yml` | Project manifest, including the `layout` allowances below. |
| `opencode.json` | OpenCode configuration. |
| `SITE_GOAL.md` | Companion-site goal; the shared site audit reads it. |

Standard root files: `README*`, `LICENSE*`, `LICENSES.md`, `CITATION.cff`,
`CHANGELOG*`, `Makefile`, `environment.yml`, `conda-lock.yml`, `moose-stack.yml`,
`requirements*.txt`, `pyproject.toml`, `setup.cfg`, `setup.py`, `.latexmkrc`,
`*.bib`, `.python-version`, `.editorconfig`, `.pre-commit-config.yaml`.

## What leaves `main`

Tracked files under these paths are reported; remove them from `main` and rely
on history (tag the last commit that had them, for example `archive/pre-cleanup`):

`reviews/`, `review/`, `tasks/`, `notes/`, `working-notes/`, `scratch/`, `tmp/`,
`.agent-runtime/`, `archive/`, `archived/`, `validation/history/`,
`validation/candidates/`, `validation/exploratory/`, `validation/scratch/`.

Superseded or failed runs stay only when the paper cites them (for example a
manuscript sentence naming `validation/superseded/`). Raw hardware logs and
large fields the paper cites but no check reads are release-asset candidates;
record their SHA-256 in provenance before moving them.

## Per-project allowances

Declare exceptions in `research-project.yml`, each with its reason; the schema
(`config/research-project.schema.json`) and `research_project.py check` validate
the block:

```json
"layout": {
  "code": ["rkpm"],
  "allow": {"VISION.md": "the scientific claim AGENTS.md names as authority"},
  "validation_allow": {"validation/study_*.json": "dated studies whose drivers are hashed numerical inputs"}
}
```

- `code`: top-level package directories used instead of, or beside, `src/`.
- `allow`: extra top-level entries mapped to their purpose. An entry that no
  longer exists is reported as an unused allowance.
- `validation_allow`: paths or glob patterns under `validation/` kept without a
  citation, mapped to the reason.

## Project tests in CI

`.github/workflows/environment.yml` builds `.devcontainer` for linux/amd64 with
the pinned devcontainer CLI, checks that the Codespaces startup path left
tracked files unchanged, then runs inside the container
`sync_agent_workflows.py --check`, `install_devcontainer.py --check`,
`agentctl check` and `agentctl layout --check`. If `scripts/ci-tests.sh` exists
it runs last, inside the container; put the project's own tests there instead of
editing the managed workflow. Nothing is published.
