---
name: preprint-preview
description: Start, check, open or stop a paper's live HTML preview (watch.py), and check delivery of the questions asked in it (select text -> Ask), which the preview server queues in the project's live OpenCode session. Use at the start of a writing or review session, when the user asks to start, open or restart the preview or the watcher, when the preview is down or shows an old build, or when a preview question did not arrive.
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

Then tell the user the address. It opens in any browser. The watcher listens
on 127.0.0.1 by default; on a remote machine (for example Krige) reach it over
an SSH forward (`ssh -L 8765:127.0.0.1:8765 <host>`) or, when the user asks,
serve it on the tailnet address with `-- --host <tailnet-ip>`. In a Codespace
use the forwarded port (keep it private).

If it fails, read the end of `watch.log`. The usual cause is a missing PDF:
the preview follows the PDF build, so build the PDF once
(latex-build skill) or pass `-- --build-pdf`. After edits, build
the PDF once per unit of work, or run `T/watch.py --request` for changes
that need no PDF; see the Live HTML preview rules in `AGENTS.shared.md`.

## Questions from the preview

Selecting text in the preview and pressing Enter (or the Ask button) opens a
box; Enter sends, Esc closes. Each question is recorded in
`.agent-runtime/preview/questions.jsonl` with the passage, its TeX source
lines, section, nearest equation and page/anchor. The preview server then
queues it (delivery `queue`) in this checkout's OpenCode session
(`T/ask_router.py`):

- target: the most recently active, non-archived root session whose location is
  this repository root or worktree; if none exists, a new session titled
  `[preview] <repo>: questions`;
- idempotent: the message ID is derived from the checkout and the question ID,
  and the chosen session is stored on the question, so a retry never duplicates;
- server: `OPENCODE_SERVER_URL` (+ `OPENCODE_SERVER_USERNAME`,
  `OPENCODE_SERVER_PASSWORD`) from the environment, else the local OpenCode
  server on loopback with `OPENCODE_SERVER_PASSWORD` or the background
  service's credentials. The browser never sees the server or its password.

In OpenCode the question arrives as a queued user message that begins
"PREVIEW QUESTION"; answer it like any user message. A question that could not
be delivered stays queued with its error, the page copies the prompt to the
clipboard, and the next Ask (or `T/ask_router.py`) retries it.

Diagnose with `T/ask_router.py --status` (server and target session),
`T/ask_router.py --dry-run` (what would be sent) and `T/ask_inbox.py`
(`--peek`, `--all`, `--json`) for the queue itself.
