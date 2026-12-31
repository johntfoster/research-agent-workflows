# Research Agent Workflows

Versioned, project-neutral agent skills for John T. Foster's research-paper
repositories. Each paper remains an independent Git repository and consumes
this repository at `.agent/shared` as a pinned submodule.

## Consumer contract

- Use OpenCode (2.x) as the agent, started in the paper repository—not a
  portfolio superproject. OpenCode is the only supported agent interface; plain
  `AGENTS.md` instructions stay readable by anyone.
- Keep paper-specific authority in the paper's root `AGENTS.md`.
- Configure routing and repository-specific checks in `agent-profile.json`.
- Keep incubating paper-specific skills in `agent_local/skills/`.
- Link `tools/agentctl` to `../.agent/shared/tools/agentctl`.

Initialize a fresh clone with:

```sh
git submodule update --init --recursive
python3 .agent/shared/tools/sync_agent_workflows.py   # AGENTS.md block + opencode.json
tools/agentctl check
```

The paper's `opencode.json` lists `.agent/shared/skills` and
`agent_local/skills` under `skills`, so OpenCode loads both catalogs in place;
nothing is copied. Route a task to the smallest relevant skill set with:

```sh
tools/agentctl route "audit the derivation"
tools/agentctl activate "audit the derivation"          # same selection, plus --provision
tools/agentctl activate --skill commit --profile manuscript --profile research
```

`--skill` selects one exact catalog name; `--profile` every skill matching that
profile's declared globs. Unknown names fail instead of selecting nothing.
`--target DIR` additionally copies the selection into a repository-relative
directory (for sandboxes that cannot read the catalogs).

Submodule updates are explicit paper commits. A core release never changes a
paper until that paper advances its pinned commit and passes its own checks.

## Research infrastructure (v0.2)

`research-project.yml` uses the JSON subset of YAML and follows
`config/research-project.schema.json`. Runtime commands need only Python 3.10+:

```sh
python3 .agent/shared/tools/research_project.py check
python3 .agent/shared/tools/research_project.py site
python3 .agent/shared/tools/research_project.py links .agent-runtime/site
python3 .agent/shared/tools/research_project.py package
```

The core contains 18 additional coordination, review, traceability, verification,
publication and provenance skills. Read-only review and session-ledger helpers
provide triage and coverage evidence, not invented reasoning or scientific proof.
See `templates/README.md` for hooks and reusable workflows. Manuscript builds are
explicit, disabled by default, and rejected while a manifest is frozen.

Run `uv run --no-project --with-requirements requirements-test.txt --with matplotlib
python -m unittest discover -s tests` before releasing a core revision.
Consumer repositories advance pins only through separate tested commits.

## HTML preprint companion site (v0.5.0)

`tools/preprint_site/` publishes a LaTeX paper as an HTML preprint on GitHub
Pages: PDF-identical equation numbers, one-second equation-reference popups,
and margin notes that open the implementing source, the symbolic derivation
check or a figure's reproduction recipe in a sliding inspector. The tools are
generic; each paper keeps only `site/site.json`, `site/data/` and its rendered
`site/manuscript/`. Run them from the paper repository root:

```sh
python3 .agent/shared/tools/preprint_site/render_manuscript.py   # needs TeX + tex4ht
python3 .agent/shared/tools/preprint_site/refresh_anchors.py --check
python3 .agent/shared/tools/preprint_site/build_site.py          # stdlib only; CI runs it
```

With `"exact_line_breaks": true` (LuaLaTeX papers) body paragraphs, list
items, the abstract and captions keep the PDF's exact line breaks and
hyphenations on wide screens (v0.6.0).

For writing and review, `watch.py` serves a live preview (v0.7.0) that
re-renders after each PDF build, so the reviewed page always follows the PDF
that will be submitted; open the printed address in any browser (on a remote
machine through an SSH forward or the tailnet). It rebuilds per unit of work
rather than per save (`--request`, `--hold`/`--release`, settle, cap, cooldown,
no rebuild without an open page). Selecting text there and pressing Ask sends
the question, its TeX source lines and page anchor straight into the project's
live OpenCode session as a queued message (`ask_router.py`, v0.12.0), or into
its OpenClaw chat with `PREVIEW_QUESTION_TARGET=openclaw`; the preview server
makes the call, so the browser never sees any credentials.

```sh
python3 .agent/shared/tools/preprint_site/start_preview.py       # prints the address
```

A paper's `pages.yml` passes the last command as `build-argv` to
`research-site.yml`. The `preprint-companion-site` skill documents the data
files, the update routine and new-paper setup. Vendored MathJax, highlight.js
and marked keep their own licenses (`tools/preprint_site/static/vendor/THIRD_PARTY.md`).

## Uniform collaboration workflow (v0.4.0)

The four collaboration checkpoints live in `AGENTS.shared.md`. They preserve
project-specific scientific authority and do not expand task authorization.
After initializing the exact shared submodule, run
`python3 .agent/shared/tools/sync_agent_workflows.py` from the consumer root. It
maintains the managed block in `AGENTS.md` and merges `opencode.json`; `--check`
reports drift and any legacy bridges from releases before 0.12, and
`--prune-legacy` removes the generated ones (see the 0.12.0 migration notes in
`CHANGELOG.md`). A local skill must not reuse a shared skill's name: OpenCode
would register both, so sync and `agentctl check` reject it.

## Standard content layout and environment CI (v0.13.0)

[`LAYOUT.md`](LAYOUT.md) defines what a paper repository's `main` holds: `paper/`,
the code (`src/` or a declared package), `experiments/`, `validation/` (only cited
results, each with provenance), `tests/`, `site/`, `submission/`, a few documented
extras, and the scaffold's infrastructure. Agent reviews, tasks, working notes and
uncited runs stay in history. `tools/agentctl layout --check` (or
`tools/check_layout.py`) reports unknown top-level entries, tracked agent-only
files and uncited validation files; project exceptions go, with reasons, in the
`layout` block of `research-project.yml`.

`install_devcontainer.py` (and therefore the bootstrapper) also manages
`.github/workflows/environment.yml`, "Tested computational environment": it builds
`.devcontainer` for linux/amd64 with the pinned devcontainer CLI, verifies that the
Codespaces startup path leaves tracked files unchanged, and runs
`sync_agent_workflows.py --check`, `install_devcontainer.py --check`,
`agentctl check`, `agentctl layout --check` and, if present, the project's own
`scripts/ci-tests.sh` inside the container. It publishes no image.

## OpenCode in Codespaces and devcontainers (v0.12.0)

`python3 .agent/shared/tools/install_devcontainer.py` writes a `.devcontainer/`
built from the paper's own environment files (`environment.yml`, an optional
`conda-lock.yml`, `moose-stack.yml` for MOOSE projects, `scripts/setup-env.sh`)
plus OpenCode 2.6.5 from its official npm package with a pinned sha512. It adds
no editor or agent extensions and no default model provider. The `sshd`
devcontainer feature (v0.12.1) lets `gh codespace ssh`, `logs` and `cp` reach
the container from the command line.

For collaborators opening a Codespace:

1. Add your own model provider key as a Codespaces secret (for example
   `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `OPENROUTER_API_KEY`); none is
   configured by default.
2. Run `opencode` in the terminal for the terminal UI, or
   `OPENCODE_SERVER_PASSWORD=<choose one> opencode serve --hostname 127.0.0.1 --port 4096`
   and open the forwarded port 4096 for the web UI. Keep forwarded ports private.
3. Optional: `python3 .agent/shared/tools/preprint_site/start_preview.py` serves
   the manuscript preview on port 8765; Ask questions go into your OpenCode
   session.
