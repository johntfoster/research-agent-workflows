---
name: preprint-preview
description: Start, check, open or stop a paper's live HTML preview (watch.py), and set up delivery of the questions asked in it (select text -> Ask) to the agent the user used last - Claude Code hooks and the Preprint Preview VS Code extension. Use at the start of a writing or review session, when the user asks to start, open or restart the preview or the watcher, when the preview is down or shows an old build, when a preview question did not arrive, or to install the VS Code extension on a machine.
---

# Preprint preview

The live preview renders the paper's HTML preprint from the PDF build and
serves it locally. It is for writing and review only and is never deployed: the
Ask feature does not exist on the published site. The tools are in
`.agent/shared/tools/preprint_site/`; below, `T/` abbreviates
`python3 .agent/shared/tools/preprint_site/`. Run everything from the paper
root. A paper has a preview when it has `site/site.json`.

## Start it

```
T/start_preview.py              # start, or reuse the running one; prints the address
T/start_preview.py --status     # exit 0 and the address if running, 1 if not
T/start_preview.py --stop       # stop a watcher start_preview.py started
T/start_preview.py -- --build-pdf   # arguments after -- go to watch.py
```

`start_preview.py` is idempotent: a watcher that answers at the address in
`.agent-runtime/preview/url` and reports this repository is reused, so calling
it at the start of every session is safe. A new watcher runs detached (it
outlives the turn), logging to `.agent-runtime/preview/watch.log`. Never start
`watch.py` in the foreground from an agent: it blocks the turn.

Then tell the user the address and how to view it: in VS Code, Command Palette
→ "Simple Browser: Show" → the address, or any browser. With the VS Code
extension installed, the preview starts and opens by itself when a paper
repository opens (settings `preprintPreview.startPreview`, `openPreview`).

If it fails, read the end of `watch.log`. The usual cause is a missing PDF:
the preview follows the PDF build, so build the PDF once
(latex-workshop-recompile skill) or pass `-- --build-pdf`. After edits, build
the PDF once per unit of work, or run `T/watch.py --request` for changes
that need no PDF; see the Live HTML preview rules in `AGENTS.shared.md`.

## Questions from the preview

Selecting text in the preview and pressing Enter (or the Ask button) opens a
box; Enter sends, Esc closes. Each question is queued in
`.agent-runtime/preview/questions.jsonl` with the passage, its TeX source
lines, section and nearest equation, and goes to exactly one receiver: the one
the user used most recently (`T/ask_router.py`).

- **Claude Code** (CLI or VS Code): hooks that `sync_agent_workflows.py`
  installs in `.claude/settings.json` wake the session the user typed in last,
  even when it is idle; the question arrives as a "PREVIEW QUESTION" system
  reminder (VS Code labels it a hook error; it is not). Answer it like a user
  message. Works with the preview in any browser.
- **Other agents in VS Code** (Codex, Copilot CLI, Gemini, Aider in a VS Code
  terminal; Codex chat tabs; Copilot Chat; the Codex side bar by clipboard):
  the Preprint Preview extension pastes the question there. Its status-bar item
  ("Ask → ...") shows and chooses the target.
- **Anything else:** the page copies a ready prompt to the clipboard, and
  `T/ask_inbox.py` (`--peek`, `--all`, `--json`) prints queued questions.

Diagnose delivery with `T/ask_router.py --status` (the `*` row receives the
next question) and `.agent-runtime/preview/vscode-ask-router.log`.

## Install the VS Code extension (once per machine)

```
T/install_vscode_extension.py           # package and install; then reload VS Code windows
T/install_vscode_extension.py --check   # exit 0 if the installed copy is this core's version
```

It installs into the VS Code server when one exists (`~/.vscode-server`, for
Remote SSH), else with `code` on PATH; over Remote SSH run it on the remote
machine. It activates in every workspace that holds this workflow core, so one
installation serves all papers. Re-run it after updating the core's pin; `--check`
reports an outdated copy. Installing changes the user's editor: do it when the
user asks for the preview set-up, not as a side effect of other work.
