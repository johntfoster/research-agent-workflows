# Shared research-agent policy

This directory is a version-pinned workflow dependency. The enclosing paper
repository is the primary context and owns all scientific authority.

1. Read the enclosing repository's root `AGENTS.md` first.
2. Treat local instructions, theory files, notation, validation records, and
   provenance as authoritative for that paper.
3. Use `tools/agentctl route "<task>"` to select the smallest relevant shared or
   paper-local skill. Read a skill only when its route applies.
4. Resolve manuscript roots, build recipes, and implementation paths from the
   paper's `agent-profile.json` and local instructions.
5. Do not inspect a sibling repository unless the user explicitly requests it
   or `research-dependencies.yml` declares an exact, commit-pinned dependency
   needed for the task.
6. A project-local instruction overrides a shared default. A local skill may
   extend the core but must use a distinct name; silent shadowing is rejected.
7. Generated environments, harness copies, caches, and run output belong under
   ignored runtime paths, normally `.agent-runtime/`.

## Collaboration checkpoints

Use these bounded checks when their conditions apply; they do not authorize
extra edits, reviews, simulations, or permission requests. Read the named
`skills/<name>/SKILL.md` even when a broad local route selects another skill.

- Resume, handoff, conflicting checkouts or changed formulation:
  `scientific-authority-resolver`.
- Author correction, later revision or final delivery of affected work:
  `author-correction-regression-guard`.
- Unexpected numerical results, failed solves or stalled refinement:
  `hypothesis-driven-numerical-troubleshooting`.
- Repeated review rounds or fixes that introduce replacement findings:
  `review-cycle-convergence-controller`, alongside the local acceptance rule.

Initialize the exact submodule and run
`python3 .agent/shared/tools/sync_agent_workflows.py` in a fresh checkout.
Use `--check` to verify installed shared skill bytes and instruction bridges.
This installs the full shared catalog without provisioning environments or
running manuscript/scientific checks; invoke only task-relevant skills.
Paper-specific instructions, acceptance thresholds and local skills remain local.
