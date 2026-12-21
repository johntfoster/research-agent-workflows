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
7. Generated environments, caches, and run output belong under
   ignored runtime paths, normally `.agent-runtime/`.
8. Keep `main` to the standard content layout in `.agent/shared/LAYOUT.md`:
   reviews, task lists, working notes and runs the paper does not cite go to
   `.agent-runtime/` or history, never to tracked paths. Check with
   `tools/agentctl layout --check`; declare project exceptions with a reason in
   `research-project.yml` `layout`.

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

- Intensive builds, sweeps, numerical tests and remote compute: `slurm-compute`.

## Figures

Draw every plot with matplotlib and export it to PGF with
`tools/figures/texfig.py`, following the `matplotlib-pgf-figures` skill. Each
figure is made at its printed width, with a transparent background, and its
text is set by the paper's own TeX engine in the document's fonts. Include it
unscaled with `\import{<dir>/}{<name>.pgf}` (packages `pgf` and `import`).
Do not add `\includegraphics` of matplotlib PDFs or PNGs. Before calling a
figure done, run `texfig.py --audit` and report any figure that does not
conform. The HTML preprint and the live preview show the same typesetting,
taken from the PDF that `texfig.save()` writes beside each PGF. Clicking a
figure there opens it enlarged.

## Live HTML preview

When a preview watcher runs (`tools/preprint_site/watch.py`; its address is in
`.agent-runtime/preview/url`), it rebuilds from the PDF build, so rebuild once
per logical unit of work, not after every file save:

- Finish a coherent set of manuscript edits, then build the PDF once.
- For edits that need no PDF build (site data, examples, code anchors), run
  `python3 .agent/shared/tools/preprint_site/watch.py --request` when done.
- Wrap a multi-step change that spans several builds in `watch.py --hold` and
  `watch.py --release`.
- Start or reuse the preview with
  `python3 .agent/shared/tools/preprint_site/start_preview.py` (never run
  `watch.py` in the foreground); see the preprint-preview skill.
- A queued OpenCode message that begins "PREVIEW QUESTION" is a question the
  user asked from the preview: answer it as a user message. When the user
  refers to one that did not arrive, read it with
  `python3 .agent/shared/tools/preprint_site/ask_inbox.py`.

Initialize the exact submodule and run
`python3 .agent/shared/tools/sync_agent_workflows.py` in a fresh checkout.
Use `--check` to verify the `AGENTS.md` block and `opencode.json`, and to report
legacy bridges from older releases (`--prune-legacy` removes generated ones).
OpenCode loads the full shared catalog in place without provisioning environments or
running manuscript/scientific checks; invoke only task-relevant skills.
Paper-specific instructions, acceptance thresholds and local skills remain local.
