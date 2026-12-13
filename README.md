# Research Agent Workflows

Versioned, project-neutral agent skills for John T. Foster's research-paper
repositories. Each paper remains an independent Git repository and consumes
this repository at `.agent/shared` as a pinned submodule.

## Consumer contract

- Open the paper repository—not a portfolio superproject—as the VS Code root.
- Keep paper-specific authority in the paper's root `AGENTS.md`.
- Configure routing and repository-specific checks in `agent-profile.json`.
- Keep incubating paper-specific skills in `agent_local/skills/`.
- Link `tools/agentctl` to `../.agent/shared/tools/agentctl`.

Initialize a fresh clone with:

```sh
git submodule update --init --recursive
tools/agentctl check
```

Activate only routed skills for a harness, for example:

```sh
tools/agentctl route "audit the derivation"
tools/agentctl activate codex "audit the derivation"
```

Install an exact working set instead of a task route by naming skills or
profiles directly. Repeat the flags to build a set:

```sh
tools/agentctl activate copilot --skill commit --profile manuscript --profile research
```

`--skill` installs one exact catalog name; `--profile` installs every skill
matching that profile's declared globs. Unknown names fail instead of
installing nothing, so a typo cannot silently produce an empty harness.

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

Run `python3 -m pip install -r requirements-test.txt` then
`python3 -m unittest discover -s tests -v` before releasing a core revision.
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
that will be submitted; open it in VS Code's Simple Browser. It rebuilds per
unit of work rather than per save (`--request`, `--hold`/`--release`, settle,
cap, cooldown, no rebuild without an open page). Selecting text there and
pressing Ask queues the question with its TeX source lines for the agent
(`ask_inbox.py`; a Claude Code prompt hook delivers it automatically).

```sh
python3 .agent/shared/tools/preprint_site/watch.py               # then Simple Browser: Show
```

A paper's `pages.yml` passes the last command as `build-argv` to
`research-site.yml`. The `preprint-companion-site` skill documents the data
files, the update routine and new-paper setup. Vendored MathJax, highlight.js
and marked keep their own licenses (`tools/preprint_site/static/vendor/THIRD_PARTY.md`).

## Uniform collaboration workflow (v0.4.0)

The four collaboration checkpoints live in `AGENTS.shared.md`. They preserve
project-specific scientific authority and do not expand task authorization.
Consumers declare harness targets in `agent-profile.json`. After initializing
the exact shared submodule, run `python3 .agent/shared/tools/sync_agent_workflows.py`
from the consumer root; `--check` detects stale copies and instruction bridges.
This installs every shared skill and non-shadowing local skill without environment
provisioning. Changed existing copies are preserved under ignored
`.agent-runtime/workflow-backups/`; unrelated third-party skills are retained.
Generated copies must not be edited as their source of truth.
