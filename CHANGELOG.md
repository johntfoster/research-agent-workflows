# v0.21.3 — Audit: citations in italics

- `audit_site.py` counts a citation in italics as part of its popup group. Its
  nested font spans ended the group early, which reported a correct citation as
  outside it.

# v0.21.2 — Preview questions: sent once, and from a worktree

- The Ask box closes at the first Enter and sends in the background, so a second
  Enter no longer sends a copy. If sending fails, the text comes back.
- `start_preview.py` started from an OpenClaw chat sends questions to OpenClaw
  without `--follow`, unless `PREVIEW_QUESTION_TARGET` is set or a chat is pinned.
- The preview of a linked git worktree also uses the chats of the repository's
  main checkout. The message names the worktree that holds the files.

# v0.21.1 — Preview questions follow the open OpenClaw chat

- `start_preview.py --follow` sends each question to the chat of this checkout
  that is open in the dashboard, else to the one used last. `--session KEY`
  still fixes one chat.
- The Ask box names the target before sending. The server checks that chat again
  and the confirmation names the chat used.
- `start_preview.py --save-settings` keeps the `PREVIEW_*` settings in a private
  untracked file, so a later start needs no environment variables.

# v0.21.0 — Preview questions, dictation and Ctrl-click without OpenCode

- Questions: `start_preview.py --session KEY` sends the preview's Ask questions
  to that OpenClaw chat; the Ask box names the target. The router refuses, and
  keeps the question, when it cannot tell which chat is right. OpenCode stays
  the default when no OpenClaw chat is set.
- Commands and skill references inside a question or passage are made inert
  (one space after the slash or dollar). No administrator access is requested.
- `start_preview.py --portal URL` accepts the page through an OpenClaw portal;
  requests from other origins are refused.
- `PREVIEW_DESKTOP_ROUTE=direct` with `PREVIEW_DESKTOP_HOST` runs Hex dictation
  and opens the Ctrl-click editor on the desktop over SSH, without the OpenCode
  desktop plugins. The plugin route stays the default.
- An undelivered question's message stays on the page for 20 seconds.
- Core CI installs poppler-utils: the figure audit test calls `pdfinfo`, and
  failed on the runner without it for v0.20.0 and v0.20.1.

# v0.20.1 — Boxed equations and Greek titles in the HTML preprint

- `render_manuscript.py`: `empheq` displays (boxed equations, side
  delimiters) are staged as ordinary equations with a framed body and the
  PDF's numbers. They used to break the tex4ht run, which lost later
  equations, sections and labels. An unsupported inner environment stops the
  render with a message.
- `render_manuscript.py`: a render with TeX errors or lost labels now exits 2
  and records `complete: false` and `missing_labels` in `meta.json`;
  `--allow-incomplete` keeps exit 0. Papers whose render had TeX errors that
  went unnoticed must fix them or pass the flag.
- Inline math made only of Greek letters in `\title` becomes Unicode in the
  page heading and title.
- `\tag{...}` numbers with braces are read correctly from the aux file.
- Tests: staging cases, and an end-to-end render with boxed displays and with
  `\eqref` and math accents in captions.

# v0.20.0 — One enforced standard for every paper

Papers drifted: one lacked affiliations, kept its macros where the HTML
preprint could not see them, and used scaled, opaque, untracked figures. The
standard is now written once and enforced everywhere.

- Paper-repository bootstrapper: a "Uniform paper standard" (title block,
  macros file, texfig figures under `figures/`, an anchor entry for every
  numbered equation, listed SymPy checks, a RUN example per figure and table,
  the shared Pages site). The scaffold writes `site/site.json`, empty
  `site/data/*.json` and `SITE_GOAL.md`.
- Environment workflow template: a new step builds the PDF and runs
  `audit_site.py` whenever the manuscript exists, and fails a manuscript
  without `site/site.json`. Consumers adopt it with
  `install_devcontainer.py --force` (its `--check` reports the drift).
- `audit_site.py`: `macro file` fails on notation macros in the `main_tex`
  preamble; `math macros` fails on a paper macro used in math but missing
  from MathJax; `SymPy notes` fails with no listed check or an unlisted SymPy
  script (`excluded: [{script, reason}]` for scripts that check no current
  equation).
- `render_manuscript.py`: MathJax macros come from the macros file and the
  `main_tex` preamble (new `texmacros.py`; `\renewcommand`,
  `\providecommand`, starred and unbraced forms; file wrappers and internal
  plumbing skipped). Papers with macros in the preamble no longer show raw
  `\tr`, `\dev`. The `\eqref` override is robust, so `\eqref` in a caption
  no longer writes a bare `#` into the aux file (TeX errors in the render).
- `texfig.py`: `save()` marks the PGF and stamps the PGF's SHA-256 in the
  PDF Subject; `--audit` adds `SCALED`, `UNTRACKED` and `OPAQUE`, and judges
  `STALE` by the stamp (file times only for unstamped figures), so it holds in
  a fresh clone.
- Matplotlib PGF figures skill: figures live in tracked `figures/`; the
  examples no longer write to `build/`.
- Tests for each check and for the scaffold's site data.

# v0.19.6 — Canonical title block for every paper

- `templates/paper/title-block.tex`: the authblk title block (author, email
  and three affiliations) every paper uses; only the title changes, and
  co-authors are added after it.
- `audit_site.py`: new `title block` check. It fails when an author has no
  affiliation or a canonical affiliation is missing from the rendered
  manuscript.
- Paper-repository bootstrapper: a paper is not bootstrapped until it uses
  the title block, mirrors it in `\hypersetup`, has its companion-site data
  files and passes the `title block` check; audits report drift.
- Preprint companion site: setup starts by checking the title block against
  the template.
- Tests: the audit accepts the canonical block and rejects a plain `\author`.

# v0.19.5 — Delegate the AI-disclosure check to a paper's own generator

- `ai_disclosure.py`: when `provenance/ai-use.yml` names a
  `"local_generator"` script inside the repository, the tool runs that script
  (passing `--check` and `--pending-date`) instead of rendering the shared
  wording. The environment workflow's disclosure check therefore no longer
  fails, or proposes replacing the statement, for papers with their own
  wording.
- Test: delegation, pass-through of `--check`, and refusal of a path outside
  the repository.
- Commit skill: documents the `local_generator` key.

# v0.19.4 — Remove title-footnote back-links from the rendered manuscript

- Companion site: `render_manuscript.py` also removes a `\thanks` footnote
  that tex4ht writes as a bare `<p>` inside `<div class="footnotes">`. Its
  back-link targeted the stripped title block (`#kt-1`), so the site link
  check failed the Pages build.
- Test: the render-helper test includes such a footnote and checks that it
  and its back-link are removed.

# v0.19.3 — Dictation in the preview's Ask box; appendix references

- Preview: the Ask box gains a microphone (Alt+M) that dictates with Hex, the
  local voice-dictation app. The page posts `/__dictate`; the server writes
  `dictate-request.json` (actions `start`, `stop`, `cancel` only) and serves
  the state back. The new desktop plugin `opencode-plugins/hex-dictate`
  (capabilities `process`, `server-write`) runs the `hex` CLI and reports the
  transcript. Install it with `install_desktop_plugins.py`.
- Preview: the marked site is also rebuilt when `build_site.py` or a static
  asset changes, not only when the marking changes.
- Companion site: `\cref`/`\Cref` to an appendix reads "appendix B" (the type
  recorded in `main.aux`, with the paper's `\crefname`), not "section B". The
  PDF's lines are kept whenever the window fits the measure, with no reflow
  toggle, and the title block's link line moves to the top bar only.
- `ai_models.json`: `gpt-6.2-sol` is "GPT-6.2 Sol" (OpenAI).
- Tests cover the dictation endpoint and appendix references.

# v0.19.2 — Keep machine and user names out of reader-facing text

- `session-ledger-builder` step 6: host names, machine names, user names and
  local paths are internal metadata; never write them into the AI-use
  disclosure, the manuscript, the companion site or commit-message prose.
  Describe sources generically.
- `commit`: disclosure wording follows the same rule ("session metadata", not
  where it was found).

# v0.19.1 — Review hovers stay in sync with the response letter

- `review-response-manager` step 8: regenerate the marked-preview hover
  sidecar whenever the response letter or matrix changes (matrix, then letter
  PDF, then sidecar, then `watch.py --request`). Hovers carry the matrix's
  one-line concern summary and the letter's exact response, never the full
  quoted reviewer comment, and each point links to its own page in the
  current letter (`anchor: page=N`, read from the compiled PDF). The
  generator must use the current letter, not a dated draft, fail on a missing
  heading or a letter older than its matrix, and be verified after each run.

# v0.19.0 — The preview watcher stops when no page is open

- Preview: the watcher stops itself after 15 minutes with no preview page
  open in any browser (`watch.py --idle-exit MIN`, `0` disables). Open tabs
  are counted by their `/__events` streams, so closing the last tab or the
  OpenCode desktop app starts the clock, and reopening within the grace period
  finds the preview running. A running build finishes first, and the stale
  `.agent-runtime/preview/url` is removed on exit.
- Tests: `test_preview.py` checks that the watcher outlives the grace period
  while a page is open and stops once it closes.

# v0.18.0 — Optional shared environment store; standing paper licenses

- `templates/env/setup-env.sh`: installs from `conda-lock.yml` when present
  (locked, per platform). Setting `RESEARCH_ENV_STORE` opts in to immutable
  shared prefixes keyed by the lock and toolchain; a checkout reuses a matching
  prefix instead of rebuilding, and a miss on the research host builds through
  Slurm. Without the variable (Codespaces, CI, collaborators) nothing changes:
  the environment is built per checkout. `RESEARCH_MOOSE_PREFIX` and
  `RESEARCH_ENV_COMPILER` select a native MOOSE stack. Gates: a clean Codespace
  builds without the store, and a second checkout reuses the stored prefix.
- `licensing-policy.json` + `tools/bootstrap_project.py`: new paper scaffolds
  get the standing licenses (code Apache-2.0, manuscripts CC-BY-4.0, third-party
  terms preserved) with `LICENSE`, `licenses/CC-BY-4.0.txt` and `LICENSES.md`.
  Existing repositories are not modified.
- Tests: `test_env_store_template.py`, licensing checks in
  `test_research_project.py`.

# v0.17.1 — Slurm jobs don't inherit an agent's egress proxy

- `tools/slurm_run.py`: submissions drop `HTTP(S)_PROXY`, `ALL_PROXY`,
  `NO_PROXY` and the proxy CA bundles (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`,
  `CURL_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS`) along with `SBATCH_*`. An agent's
  per-process egress proxy refuses connections from jobs ("proxy
  authorization required", untrusted issuer), which broke every package
  download in a Slurm job; the variables also carried proxy credentials into
  the job environment.
- `skills/slurm-compute`: jobs submitted by hand from an agent shell must do
  the same (`sbatch --export=NONE,...` or `env -u ...`).
- Tests: `test_job_environment_drops_agent_proxies_and_sbatch_overrides`.

# v0.17.0 — Ctrl-click to the TeX source; explained review changes

- Preview: Ctrl-click (Cmd-click) a word or displayed equation to open its TeX
  source at that line in a terminal editor of the OpenCode desktop session. `watch.py` locates the
  word by its neighbours (or the equation's `\label`) and writes
  `.agent-runtime/preview/open-request.json`; the new desktop GUI plugin
  `opencode-plugins/tex-source-open` reads it through the OpenCode server in
  the routed session's directory and starts a terminal there running the
  editor at the line (`PREVIEW_EDITOR`/`VISUAL`/`EDITOR`, else nvim or vim;
  `PREVIEW_OPEN_IN=panel` opens the file view instead). OpenCode Desktop runs
  GUI plugins only from its own machine, so `tools/install_desktop_plugins.py
  [--host H] [--check]` installs the plugin where the desktop app runs;
  `sync_agent_workflows.py` removes old `opencode.json` entries for it.
- `review_diff.py --report`: coverage of the private explanation sidecar
  (unexplained changes with their text, stale entries, over-broad text
  snippets, points that explain nothing), also written as `coverage.json`
  beside the marked build. Change text is extracted without marker-tag
  fragments; `--draft-from` keeps the reviewer of ids such as `B-edit-1` and
  names such as `Editor`.
- `review-response-manager`: fix the submitted baseline, record matrix
  `labels`, and explain every change of the marked preview with an honest,
  regenerable sidecar (step 7). `preprint-preview` documents Ctrl-click, the
  coverage report, and a "Just open it" path that opens a running preview
  (reusing its tab) without starting or rebuilding anything.
- Tests: Ctrl-click location and open requests (editor argv), the `/__open`
  endpoint, removal of retired plugin entries from `opencode.json`, coverage and
  draft id forms.
- Marked view: a display that only gained its equation number (an unnumbered
  `\[ \]`, `equation*` or `align*` row that is now numbered) is no longer shown
  twice, red and blue. `review_diff.py` collapses such latexdiff pairs into the
  current display between `\DIFnumbegin{rows}` and `\DIFnumend`, with
  `\DIFnumrow` on each newly numbered row; the HTML preview and the marked PDF
  mark those numbers alone (blue, underlined). Rows numbered in the baseline
  stay plain, and a display whose label alone changed is shown unmarked. The
  baseline's numbering is read from its flattened source, since latexdiff
  unnumbers every deleted display.
- Marked PDF in the preview's style: added text blue and underlined, deleted
  text red and struck through (lua-ul under LuaLaTeX), changed formulas
  coloured whole; deleted displays drop their `\label`s, so amsmath no longer
  reports duplicate labels from deleted `align*` rows.
- The watcher rebuilds the marked view when `review_diff.py` changes, not only
  when the manuscript does.

# v0.16.0 — Schedule intensive research work through Slurm

- Route intensive builds, tests and sweeps to the new `slurm-compute` skill.
- Add a standard-library helper for native submission and staged x86 runs,
  with dependent result collection, run manifests and checksum-gated cleanup.
- Document host configuration and support optional project compute settings.

# v0.15.2 — keep the registry's model attribution

- `tools/ai_disclosure.py`: a model already recorded under any tool in
  `provenance/ai-use.yml` is no longer re-added under the harness a commit
  line happens to mention (e.g. "deepseek-v4-flash (assistant); Codex …
  worker" filed DeepSeek under OpenAI Codex). History only adds models that
  are missing; the registry's attribution is authoritative.
- Tests: `test_registry_attribution_is_kept`.

# v0.15.1 — disclosure wording for co-authored papers

- `tools/ai_disclosure.py`: `provenance/ai-use.yml` may set
  `wording.authors: "plural"` ("the authors used …", "The authors take full
  responsibility …") and `wording.responsibility`, which replaces the default
  sentences after the list of uses with a paper's own text (for example its
  existing author-approval sentence). Defaults are unchanged.
- Tests: two new cases in `tests/test_ai_disclosure.py`.

# v0.15.0 — AI-use disclosure derived from the commit history

- Commit process logs use current-task work and repository evidence; the
  session ledger supplies sanitized model and session attribution only.
- `tools/session_ledger.py`: metadata-only adapters for Claude Code
  (`~/.claude/projects`), Codex (`~/.codex/sessions`), OpenCode
  (`opencode.db` read-only, legacy `storage/session`, or the running server
  via `opencode_api.py`) and OpenClaw (`openclaw sessions --json`, or legacy
  session JSONL). Sessions match by working directory against the repository,
  its Git worktrees and `--alias` paths (moved checkouts). `--auto` scans this
  machine's default stores, `--remote HOST` runs the same indexer over SSH and
  merges its metadata, `--since-last-commit` sets the window, and
  `--format fields` prints the `AI model(s):`/`AI session(s):` lines. No
  message text is read into the output. The legacy `--source` scan is kept.
- New `tools/ai_disclosure.py` (shared form of the per-paper
  `update_ai_disclosure.py`): the tool/model list comes from the
  `AI model(s):` lines of manuscript-affecting commits, merged with the
  registry's historical entries; models seen in history but missing from
  `provenance/ai-use.yml` are added to it. Names and providers come from
  the new `tools/ai_models.json` (unmapped ids are added verbatim with a
  warning). Projects keep paths (`outputs`), wording (`wording.laboratory`)
  and the generator label in `ai-use.yml`. `--check` fails when the registry
  or the statement lags the history; `--hook` regenerates and stages them.
- `templates/hooks/pre-commit` runs `ai_disclosure.py --hook` when
  `provenance/ai-use.yml` exists (skipped while the manuscript freeze is
  on); `commit.sh` exports `AI_DISCLOSURE_MESSAGE_FILE` so the pending
  commit's models are included in that same commit. The environment
  workflow template runs `ai_disclosure.py --check` in the container.
- `commit`, `commit-process-synthesizer`, `session-ledger-builder` skills:
  fill `AI model(s):` and `AI session(s):` from the ledger.
- Tests: `tests/test_ai_disclosure.py` (adapter fixtures, remote mode,
  history-derived list, check mode, pre-commit hook).

# v0.14.1 — Site workflow can build the manuscript PDF

- `research-site.yml` gains an opt-in `build-pdf` input (default `false`;
  existing consumers are unchanged). When true, it compiles
  `authority.manuscript` from `research-project.yml` with latexmk from the
  repository root (so `./.latexmkrc` applies; `-pdf` is added only when no rc
  file sets `$pdf_mode`), inside a TeX Live container pinned by digest
  (`texlive-image`, default `texlive/texlive@sha256:24face11…4b68`, run with
  `--network none`), and copies the result to `site/manuscript/main.pdf`,
  where `build_site.py` publishes it. A LaTeX failure fails the job with the
  log tail and a file annotation; a non-relative or missing manuscript path
  and an undigested image are rejected. The public site therefore always
  carries the PDF of the committed sources, without committing a PDF.
- Not cached: the image pull (~1 min) dominates and a multi-GB image cache
  would cost as much to restore; latexmk aux files are rebuilt each run so
  the PDF never depends on stale state.
- Tests: `tests/test_site_workflow.py` (6), including the run script executed
  against a stubbed `docker`.

# v0.14.0 — Clean | Marked review views in the preview

- `preprint-preview`: with a diff baseline (`review.baseline` in
  `research-project.yml`, schema-validated, or `watch.py --baseline <ref>`)
  the live preview adds a Marked view of the manuscript with the changes
  since that Git ref, a Clean | Marked toggle that keeps the position
  (nearest section/equation label), next/previous change navigation (◀ ▶,
  `n`/`p`) with a change count, the marked copy's build time, and a PDF of
  the marked copy (`/__marked.pdf`). No baseline: unchanged behaviour.
- New `tools/preprint_site/review_diff.py`: flattens the baseline (`git
  show`, no checkout) and the working tree, runs latexdiff (CFONT,
  whole-formula math markup, no citation markup, `\label` not a safe
  command), renders through the same tex4ht pipeline from a shadow root,
  and falls back to coarser markup (math coarse, off, paragraph diff) when
  latexdiff or the render fails. Deleted formulas stay visible, without
  their labels and tags.
- `watch.py` rebuilds the marked copy after each clean rebuild (it may lag)
  and serves it under `/marked/`. Ask works from both views and is always
  located in the clean sources; the question records the view.
- Hover explanations in the Marked view from a private sidecar under
  `.agent-runtime/` (`review.annotations`, `preview-review-annotations/1`
  JSON): each change maps to review points by snippet/label entries, else
  its nearest enclosing equation, subsection or section label; popups quote
  the request and response and link the response letter; unexplained
  changes are styled and can be filtered. `review_diff.py --draft-from`
  drafts the sidecar from a response matrix.
- Local preview only, enforced: `build_site.py` never reads the review
  settings, refuses a marked render without the watcher's internal
  `--local-review`, and never copies `diff.pdf`/annotation data; a test
  builds the public site with review mode on and checks that no marked
  view, toggle, diff asset or reviewer text appears.
- Tests: `tests/test_review_diff.py` (13).
- **Project-owned devcontainer opt-out.** `research-project.yml` accepts
  `"devcontainer": {"managed": false, "reason": "..."}` (schema-validated; the
  reason is required, and `research_project.py check` reports a missing one).
  With it, `install_devcontainer.py` neither writes nor checks the managed
  `.devcontainer` files or the seeded `scripts/setup-env.sh`/`environment.yml`,
  but still manages `.github/workflows/environment.yml`, which builds whatever
  `.devcontainer` the repository has (for example one based on a prebuilt MOOSE
  image). Before this, `install_devcontainer.py --check` in the environment
  workflow failed on every project-owned container.

# v0.13.3 — open the preview in the OpenCode desktop app

- `preprint-preview`: new "Open it for the user" section. In the OpenCode
  desktop app the agent opens the preview in the app's own browser (the
  `browser` tools), which reaches the server's network directly, so no SSH
  forward, tailnet address or tunnel is needed. The first navigation of a
  session often times out once; the skill retries once before diagnosing.
  The SSH-forward, private-address and Codespace routes remain for other
  browsers.

# v0.13.2 — environment CI fetches full history

- `templates/workflows/environment.yml` checks out with `fetch-depth: 0`.
  Provenance and evidence tests read earlier commits (`git show <sha>:path`),
  which a shallow clone lacks (first seen on locally-conservative-fft-rkpm#1:
  28 tests errored). Consumers: `install_devcontainer.py --force` after the
  pin advance.

# v0.13.1 — conformance on pull requests

- `research-conformance.yml` and `core-ci.yml` check out the pull request's head
  commit instead of GitHub's synthetic merge commit. The process-log check read
  `git log -1`, which on a pull request is "Merge … into …", so every pull
  request failed conformance (first seen on locally-conservative-fft-rkpm#1).
  Pushes are unchanged.

# v0.13.0 — standard content layout and the environment CI workflow

- **`LAYOUT.md`** defines the content of a paper repository's `main`: `paper/`
  (manuscript only), `src/` or a declared package, `experiments/`, `validation/`
  (only cited results, each with provenance), `tests/`, `site/`, `submission/`,
  documented extras (`figures/`, `examples/`, `docs/` for user-facing docs,
  `scripts/`, `tools/`, `provenance/`, `references/`, `data/`, `licenses/`), the
  scaffold's infrastructure and standard root files. Reviews, tasks, working notes
  and uncited runs leave `main` and stay in history.
- **`tools/check_layout.py`**, also `agentctl layout [--check] [--json]`, reports
  unknown top-level entries, tracked files under agent-only paths and validation
  files that no provenance record, paper, site, test, Makefile or code path cites.
  Standard library only.
- **`layout` block in `research-project.yml`** (`code`, `allow`,
  `validation_allow`, each exception with a reason), validated by the schema and
  by `research_project.py check`.
- **`.github/workflows/environment.yml`** ("Tested computational environment") is
  template-managed by `install_devcontainer.py` and written by the bootstrapper.
  It builds `.devcontainer` for linux/amd64 with `@devcontainers/cli@0.93.0`,
  checks that the startup path leaves tracked files unchanged, and runs
  `sync_agent_workflows.py --check`, `install_devcontainer.py --check`,
  `agentctl check`, `agentctl layout --check` and an optional repository-owned
  `scripts/ci-tests.sh` inside the container. Read-only permissions; nothing is
  published. It replaces per-project container workflows copied between repos
  (one pilot's copy named another paper's image and test script).
- Consumers: advance the pin, run `install_devcontainer.py --force`, delete any
  copied container workflow, then work through `agentctl layout --check`.

# v0.12.1 — devcontainer: SSH server for command-line access

- `templates/devcontainer/devcontainer.json` adds the
  `ghcr.io/devcontainers/features/sshd:1` feature. Without an SSH server in the
  container, `gh codespace ssh`, `gh codespace logs` and `gh codespace cp` fail,
  so a Codespace could not be checked or driven from the command line (found
  in the first hosted Codespace check of the v0.12.0 template). Plain
  `docker build` of `.devcontainer` is unaffected; features apply only through
  the devcontainer CLI and Codespaces.
- Consumers: `python3 .agent/shared/tools/install_devcontainer.py --force`
  after advancing the pin.

# v0.12.0 — OpenCode only: skills in place, Ask → OpenCode, devcontainer with pinned OpenCode

OpenCode 2.x is the only supported agent interface. Support for Claude Code,
Codex, Copilot and Gemini as harnesses is dropped; `AGENTS.md` stays plain and
readable by anyone.

- **Skills load in place.** `sync_agent_workflows.py` writes or merges the paper's
  `opencode.json` (`skills: [".agent/shared/skills", "agent_local/skills"]`,
  `instructions: [".agent/shared/AGENTS.shared.md"]`; other keys kept) and the
  managed `AGENTS.md` block. It no longer generates CLAUDE.md, GEMINI.md,
  `.github/copilot-instructions.md`, the `.claude/settings.json` preview hooks or
  any skill copies (`.claude/`, `.agents/`, `.codex/`, `.github/skills`,
  `.opencode/skills`). Verified on OpenCode 2.6.5 with `GET /api/skill`: project
  `opencode.json`, `opencode.jsonc`, `.opencode/opencode.json` and
  `.opencode/opencode.jsonc` are all read; relative paths resolve against the
  checkout (worktrees included); a missing directory is ignored.
- **No shadowing.** OpenCode registers two skills with the same name side by side,
  and it also loads `.claude/skills`, `.agents/skills` and `.opencode/skills` on its
  own. Sync rejects a local skill whose frontmatter name equals a shared one;
  `agentctl check` fails on an `opencode.json` without the catalogs and on any
  skill in those auto-loaded folders that duplicates a catalog name.
- **Legacy bridges.** `--check` reports them (exit 1); `--prune-legacy` removes the
  generated ones only: symlinks, copies equal to a committed version of that skill
  in the shared or local history, bridge files holding nothing but the managed
  block, and the managed preview hooks. Hand-edited files are kept and listed as
  manual. Backups go to `.agent-runtime/workflow-backups/pre-0.12/`.
- **Profiles.** `harnesses` is `{"opencode": {}}`. The schema still accepts the old
  keys (claude, codex, copilot, codex-legacy, gemini) as deprecated; sync ignores
  them with a note. `agentctl activate [opencode] <query>` selects skills without
  copying (`--target DIR` still copies); dropped harness names fail.
- **Ask → OpenCode.** `ask_router.py` queues each question (selected text, TeX
  source lines, section, equation, page/anchor) in the most recently active,
  non-archived root session at this checkout, or creates
  "[preview] <repo>: questions". Message IDs derive from the checkout and the
  question ID and the chosen session is stored on the question, so retries are
  idempotent. Server: `OPENCODE_SERVER_URL` (+ `OPENCODE_SERVER_USERNAME`,
  `OPENCODE_SERVER_PASSWORD`), else the user's loopback OpenCode server with
  `OPENCODE_SERVER_PASSWORD` or `~/.config/opencode/service.json`
  (`tools/opencode_api.py`, standard library). The preview server calls OpenCode;
  the browser never sees the password. Undelivered questions stay queued and are
  retried on the next Ask.
- **Removed:** the Claude Code hooks, the session registry and its paste paths
  (`--wait`, `--end`, `--register`, `--claim-for`, `--requeue`), `ask_inbox.py
  --hook`, the VS Code extension (`tools/preprint_site/vscode/`,
  `install_vscode_extension.py`) and the "Simple Browser" instructions. The
  preview prints its address for any browser (SSH forward or tailnet remotely).
- **Devcontainer template** (`templates/devcontainer/`, `templates/env/`,
  `tools/install_devcontainer.py`; the bootstrapper installs it): built from the
  repository's `environment.yml` (+ `conda-lock.yml`), `moose-stack.yml` and
  `scripts/setup-env.sh` (Miniforge 26.9.4-2, sha256-pinned), plus OpenCode
  2.6.5 from `@opencode/cli-linux-{x64,arm64}` checked against the npm sha512.
  Base image pinned by digest. No editor or agent extensions, no default model
  provider: collaborators add their own key as a Codespaces secret and run
  `opencode` or `opencode serve` on a private forwarded port.
- Skills updated: preprint-preview, preprint-companion-site, codespace-reproducer,
  paper-repository-bootstrapper, commit, latex-build. Tests: a schema-enforcing
  OpenCode stub validates every Ask request against the pinned 2.6.5 OpenAPI
  document (`tests/contract/`).

## Consumer migration (one paper at a time)

1. On a branch, advance `.agent/shared` to the v0.12.0 commit.
2. In `agent-profile.json`: set `"harnesses": {"opencode": {}}` and replace any
   `latex-workshop-recompile` route with `latex-build`.
3. `python3 .agent/shared/tools/sync_agent_workflows.py --check` to see drift and
   legacy bridges, then `python3 .agent/shared/tools/sync_agent_workflows.py
   --prune-legacy`. Review anything reported as manual and remove or rename it by
   hand; `.gitignore` entries for the old folders may stay.
4. `tools/agentctl check`; confirm OpenCode lists the skills
   (`opencode api` or `GET /api/skill?location[directory]=<checkout>`).
5. `python3 .agent/shared/tools/install_devcontainer.py` (`--force` to replace an
   older container recipe); move project-specific setup to
   `.devcontainer/post-create.local.sh` and drop LaTeX Workshop settings.
6. Commit `opencode.json`, the AGENTS.md block, the removals and the pin together.

# v0.11.0 — latexmk replaces LaTeX Workshop

- **Breaking rename:** skill `latex-workshop-recompile` → `latex-build`. It builds
  with `latexmk` from the repository's own `.latexmkrc` / declared build target
  (`-interaction=nonstopmode -halt-on-error -file-line-error`), with no editor
  extension. Removed: LaTeX Workshop recipes, `latex-workshop.refresh-viewer`,
  VS Code preview-reload and inotify troubleshooting. Added: `latexmk -pvc` for
  interactive rebuild-on-save, optional `chktex` and `texlab` (LaTeX language
  server) diagnostics, `latexmk -C` for stale auxiliaries.
- `matplotlib-pgf-figures`, `preprint-companion-site`, `preprint-preview` and
  `watch.py` refer to `latex-build` / `latexmk -pvc` instead of LaTeX Workshop.
- Consumers: before advancing the pin, replace `latex-workshop-recompile` with
  `latex-build` in `agent-profile.json` routes (known: locally-conservative-fft-rkpm,
  anisotropic-biot-tensor, four-phase-compressible-fracture). The name keeps the
  `latex-*` prefix, so the `manuscript` profile still selects it.
- Not in this release: the VS Code preview extension and the Ask router's VS Code
  delivery (they move to OpenCode in the OpenCode-only release).

# v0.10.1 — preprint renderer: generated tables, fallback inputs and PGF wrappers

- `render_manuscript.py` replaces siunitx `S` columns by `r` columns for tex4ht,
  wrapping each number of a generated `\...Rows` macro in `\num[options]`, so
  generated tables render in the HTML preprint with the PDF's rounding.
- `\IfFileExists` fallback branches that name a missing file are skipped when
  collecting sections (`render_manuscript.py`) and labels (`refresh_anchors.py`).
- `\figureimport{x}` resolves to `x.pgf` when only the PGF wrapper exists
  (`siteconfig.py`).

# v0.10.0 — preview questions reach the agent used last; preview start-up and VS Code extension

- New skill `preprint-preview`: start, check, open or stop the live preview and
  set up Ask delivery. `agent-profile.json` routes preview, watcher and Ask
  requests to it.
- `tools/preprint_site/start_preview.py` starts the watcher once, detached
  (log in `.agent-runtime/preview/watch.log`), or reuses the one running for
  this repository; `--status`, `--stop`, arguments after `--` go to `watch.py`.
  `watch.py`'s `/__state` now reports the repository root, so a watcher for
  another paper on the same port is not mistaken for this one.
- `tools/preprint_site/ask_router.py` gives each question to exactly one
  receiver, the one the user used most recently, through a session registry in
  `.agent-runtime/preview/sessions/`. Claude Code sessions sign in through
  hooks (`--wait` as an `asyncRewake` hook on SessionStart, UserPromptSubmit and
  Stop; `--end` on SessionEnd): the target session is woken even when idle. A
  busy target keeps its question until its next turn; other sessions never take
  it. Linux only (`/proc`).
- VS Code extension `research-agent-workflows.preprint-preview`
  (`tools/preprint_site/vscode/`), installed once per machine with
  `install_vscode_extension.py` (`--check` reports an outdated copy; over
  Remote SSH it installs into the VS Code server). It starts and opens the
  preview when a paper repository opens, and delivers questions to an agent in
  a VS Code terminal (pasted and sent), a Codex chat tab (pasted), Copilot Chat
  (filled in) or the Codex side bar (clipboard), chosen from its status-bar
  item. Deliveries time out and are requeued on failure. Claude Code targets are
  left to the hooks.
- `sync_agent_workflows.py` installs the preview hooks in `.claude/settings.json`
  of papers with `site/site.json` (removes them elsewhere), keeping every other
  hook and setting; `--check` reports missing hooks.
- `ask_inbox.py --hook` does nothing outside Claude Code, since Copilot in VS
  Code also runs the hooks in `.claude/settings.json`.
- Skill `commit`: every commit is pushed (submodule commits first, never
  forced) and, for a paper on `main`, the companion-site deploy is followed to
  the end (`gh run watch`), with `pages.yml`'s core pin kept equal to the
  `.agent/shared` pin.
- Tests: the published site contains nothing of Ask; router routing, requeue
  and dead receivers; `start_preview.py` start, reuse and stop; extension
  packaging; sync's hook management.

# v0.9.0 — one companion site for every paper: conformance audit, natbib citations, printed DOIs

- New `tools/preprint_site/audit_site.py`: checks that a paper's site has
  every feature the skill promises — PDF line breaks with a capture identical
  to the PDF, deployment through `research-site.yml` and the shared builder,
  a clean render with the PDF's equation numbers, citation popups and DOI
  links, a code-note entry (mapped or explained) for every numbered equation
  with `refresh_anchors.py --check` passing, SymPy notes for the SymPy
  scripts of the current manuscript, a RUN example for every figure and
  table, PGF figures (`texfig.py --audit`) and the local Ask hook. It must
  report `0 failing feature(s)` before a site change is committed.
- `preprint-companion-site` skill: a new "One site for every paper" section.
  Every paper gets every feature; a missing one is a recorded gap, not an
  omission; LaTeX differences are fixed in the shared tools. Setup now
  requires PDF line breaks, PGF figures, an entry for every equation,
  derivation checks, an example per figure and table, `SITE_GOAL.md`, the Ask
  hook and the audit.
- `render_manuscript.py`: citations are wrapped in `<span class="cite">`
  whatever the citation package (tex4ht leaves natbib's numeric citations
  bare, so their hover popups never appeared), and DOIs printed by the
  bibliography style (plainnat's `dx.doi.org` links) become the same
  `<a class="doi">doi:…</a>` link as DOIs taken from the `.bib`.
- `texfig.py --audit`: with a `site/site.json`, resolves paths from the
  repository root and follows its `input_macros`, as the renderer does, so a
  paper including figures through its own wrapper (`\figureinput{x.pgf}`) is
  audited; the default main file is `site.json`'s `main_tex`.

# v0.8.1 — preprint renderer: input wrappers, PGF figures without a PDF, equation crefs

- `site.json` key `input_macros` (macro → directory): a paper's own `\input`
  wrappers, such as `\paperinput{sections/x.tex}` that resolves against
  `paper/`, are read as plain `\input` from the repository root. Section
  discovery, figure discovery, staging, anchor refresh and the watcher's render
  key all follow them, and staged files keep their root-relative paths, so a
  manuscript and macros file outside the root (`paper/main.tex`,
  `paper/defs.tex`) render. Section discovery also skips `\input` arguments
  that are macro parameters (`#1`).
- `site.json` key `pgf_without_pdf`: `stop` (default, unchanged) or `typeset`.
  With `typeset`, a matplotlib PGF figure whose PDF is missing or older than
  the PGF is set alone in a `standalone` document (`pgf_preamble`, default
  `\usepackage{lmodern}`) into `.agent-runtime/pgf-figures/`, cached by
  modification time, so papers with figures not yet regenerated by
  `texfig.save()` render without writing beside the figures.
- Single-label `\cref`, `\Cref` and `\ref` to an equation label now render
  as `equation (n)`, `Equation (n)` and `n` instead of `??`; equations stay TeX
  for MathJax, so LaTeX never sees their labels.
- The author name in the title block drops `\thanks{...}` as it already
  dropped `\footnote{...}`.

# v0.8.0 — matplotlib PGF figures in the paper's fonts; figure viewer

- New skill `matplotlib-pgf-figures` and helper `tools/figures/texfig.py`.
  Every plot is drawn with matplotlib and exported to PGF. The paper's TeX
  engine sets its text and mathematics in the document's fonts, at the printed
  width (a fraction of `\textwidth`). The figure is never scaled, and its
  background is transparent. `texfig.save()` writes `<name>.pgf` for
  `\import` and `<name>.pdf` from the same typesetting. The `.pgf` defines
  `\mathdefault` itself. An optional `figure-style.json` holds the paper's
  engine, text width, base font size and preamble. `texfig.py --check` rejects
  non-TeX fonts. `texfig.py --audit` lists every graphic a manuscript includes
  and whether it conforms. `AGENTS.shared.md` adds a Figures section, and
  `agent-profile.json` routes plotting requests to the skill.
- `render_manuscript.py` handles `\import{dir/}{x.pgf}` and `\input{x.pgf}`.
  It rasterizes the `x.pdf` beside each PGF figure at its printed width, and
  stops if that PDF is missing or stale. Section discovery skips `.pgf`
  inputs. Every figure also gets `fig/<name>.svg`, and PNGs keep their
  transparency (`pdftocairo -transp`). `watch.py` adds figure files to the
  render key, so a regenerated plot refreshes the preview even when the aux
  file is unchanged.
- Figure viewer (`manuscript.js`, `style.css`): a click anywhere in a figure,
  except its links and margin notes, or Enter on a focused figure image,
  opens it enlarged in a modal lightbox. It shows the vector copy, falling back
  to the PNG, with the caption below. Zoom with the buttons, `+`/`-`/`0`/`1`,
  Ctrl/⌘ + wheel or a pinch, and double-click; drag to pan. Esc, × or a
  backdrop click closes it, and focus returns to where it was. The open figure
  is kept in `sessionStorage`, so it reopens after the live preview reloads.
  A click that ends a text selection does not open it, so the preview's Ask
  keeps working.
- Reference popups (`manuscript.js`, `style.css`): citations and section or
  appendix references get the same 1 s hover (or keyboard focus) preview as
  equation references. A citation shows its bibliography entry, with the DOI
  opening in a new tab; a section reference shows the heading and the
  section's first paragraph (looking into its first subsection when the
  section opens with one). The popup stays open while the pointer is over it,
  so its links can be clicked; links inside it open no popups of their own.
- Preview Ask (`preview/preview.js`): Enter sends the question and closes the
  box, Shift+Enter starts a new line, Esc clears and closes; Enter with
  manuscript text selected opens the box. A short notice confirms the queued
  question instead of the panel's text.
- Typography follows the article class. Title, authors and affiliations are
  centred at `\LARGE`/`\large`, with affiliations in italic. Section and
  subsection heads are bold at `\Large`/`\large`. Run-in `\paragraph` heads
  are bold. The abstract title is centred, bold and `\small`. tex4ht font
  classes (`cmbx-*`, `cmti-*`, `cmtt-*`, ...) get their weight, slant and family,
  so `\textbf` and `\emph` appear as they do in the PDF.
- Tables match booktabs. `render_manuscript.py` (`tabular_rules`) copies
  tex4ht's `\toprule`/`\midrule`/`\bottomrule` from its discarded stylesheet
  onto the rows as classes. It merges each run of `\cmidrule` rows into one row
  of trimmed rules and drops tex4ht's trailing empty row. Float tabulars are
  centred at text size, with booktabs rule spacing and no cell borders.
- Tests: `tabular_rules` on tex4ht booktabs output; PGF figure mapping, section discovery past `.pgf` inputs, and the
  self-contained `.pgf` header.

# v0.7.0 — live preview with Ask; lists, abstract, captions and broken formulas line for line

- Add `tools/preprint_site/watch.py`: a local live preview of the HTML preprint
  for writing and review. It re-renders from the PDF build (aux, bbl, line
  capture checked against the PDF), so the reviewed page follows the submitted
  PDF; it writes only under `.agent-runtime/preview/` and never touches the
  published `site/manuscript/`. Pages reload after each rebuild and keep their
  scroll position; a badge shows the build state or error, and the last good
  preview stays up when a build fails. Stdlib only; falls back to the next free
  port and records the address in `.agent-runtime/preview/url`.
- Rebuild per unit of work, not per save: a finished PDF build, an explicit
  `watch.py --request`, or site-data changes trigger it; source saves only with
  `--build-pdf`. `--hold`/`--release` pause and resume (holds expire after
  10 min); bursts are settled (`--settle`) and capped (`--max-wait`); builds are
  spaced by a cooldown of at least twice the last build; with no preview page
  open the preview is only marked out of date; an unchanged render input skips
  the render; builds run under `nice`. `AGENTS.shared.md` and
  `latex-workshop-recompile` now ask agents to build once per unit of work.
- Ask: select text in the preview, type a question, and it is queued in
  `.agent-runtime/preview/questions.jsonl` with the passage (formulas as TeX,
  line-break hyphens removed), its TeX source lines, section and preceding
  equation; a ready prompt is copied to the clipboard. `ask_inbox.py` hands
  questions to any agent; `--hook` delivers them through a Claude Code
  `UserPromptSubmit` hook.
- `render_manuscript.py`: `--output`, `--stage` (kept tex4ht working
  directory), `--passes` (one pass reuses the stage's cross-references; about
  15 s instead of 45 s here) and `--timings`; the line capture now runs
  alongside tex4ht. Three passes stay the default and reproduce the previous
  output byte for byte. `build_site.py`: `--manuscript`.
- Tests: `tests/test_preview.py` (source lookup, inbox and hook, hold expiry,
  server injection and endpoints).
- `texbreaks.py` also sets list items, the abstract and float captions line
  for line, each at the measure TeX used (width, left offset, size and
  leading as CSS variables on the block; `manuscript.js` aligns the offset
  with the text block). `texbreaks.lua` reports a list item's label and
  `\labelsep` (shown in place of the browser's marker in PDF-lines mode) and
  the `\itemindent` of list paragraphs (the abstract's first-line indent).
- A line break inside inline math no longer forces the paragraph to reflow:
  the formula's source is split after the outer-level relation or binary
  operator that ends the line (named by the recorded last glyph, chosen by
  glyph count when several match; otherwise the paragraph still reflows). A
  hidden-in-PDF-mode spacer keeps the operator's space when the text reflows.
- `manuscript.js` measures a line by its text and formula boxes, not by
  MathJax's visually hidden MathML copy, which reached past the visible
  formula and made `fit()` tighten and shrink lines that already fitted.
- Clearer reflow reasons: "not in an HTML text block" (headings, title,
  tables, bibliography) and "measure varies within the paragraph". Tests for
  captions, list items, the abstract, formula splits and a LuaLaTeX capture
  of a list label, a quotation indent and a forced break inside math.


# v0.6.0 — PDF line breaks in the HTML preprint

- Add opt-in exact line breaking (`"exact_line_breaks": true` in a paper's
  `site/site.json`, LuaLaTeX papers). `texbreaks.lua` records every line TeX
  sets while the renderer re-runs the paper's unedited source; the run's text
  is checked against the published PDF line by line. `texbreaks.py` aligns
  the lines with the rendered HTML (inline math as one token, hyphenations
  and explicit dashes handled, inline tags reopened across lines) and wraps
  each line of a body paragraph in a span. Paragraphs that cannot be matched
  exactly are left to reflow and counted.
- The stylesheet shows those lines justified in Latin Modern Roman 10 at the
  PDF's size, leading and measure when the window is wide enough, with TeX's
  interword shrink; `manuscript.js` fits the rare overfull line and offers a
  PDF/reflow toggle. Latin Modern fonts are vendored under the GUST Font
  License.
- Tests for alignment, hyphenation, dashes, inline math, display-split
  paragraphs, reflow fallbacks and (with LuaLaTeX) a real capture. 43 tests pass.

# v0.5.0 — HTML preprint companion site

- Add `tools/preprint_site/`: tex4ht manuscript rendering with PDF equation
  numbers and DOI-linked bibliography, equation-reference hover popups, and
  margin notes for implementing code, SymPy derivation checks and figure
  reproduction recipes, opened in a sliding inspector with a highlighted code
  viewer. All paper-specific settings come from the paper's `site/site.json`
  and `site/data/`; an optional `site/static/` overlays the shared assets.
- Add the `preprint-companion-site` skill and its route.
- Vendor MathJax 3.2.2, highlight.js 11.10.0 and marked 12.0.2 with their
  licenses in `static/vendor/THIRD_PARTY.md`.
- Add fixture tests for the site build, derivation-anchor failures,
  example-free papers, missing configuration, anchor checks and renderer
  helpers. 37 tests pass.

# v0.4.1 — legacy discovery-link migration

- Preserve legacy skill symlinks in runtime backups and replace only the discovery
  link, never its original skill source. Add a migration regression test.

# v0.4.0 — collaboration checkpoints and uniform harness installation

- Add scientific authority, author-correction regression, hypothesis-driven
  numerical troubleshooting, and review-cycle convergence skills.
- Add conditional shared-policy routing while preserving local scientific authority.
- Install and verify the complete shared catalog and managed instruction bridges
  with a repeatable fresh-checkout command; preserve local skill overlays.
- Use `.agents/skills` for Codex with `.codex/skills` compatibility copies.

# Changelog

## 0.3.1 — 2026-09-21

- `agentctl activate` accepts `--skill NAME` (repeatable) and `--profile NAME`
  (repeatable) to install an exact curated working set per harness, alongside
  the existing task-query route. Unknown skill or profile names fail with a
  clear error instead of silently installing nothing, and the query argument
  is now optional.
- Add regression coverage for named/profile activation and its three failure
  paths. 26 tests pass.

## 0.3.0 — 2026-09-21

- Add `manuscript-acceptance-cycle` (scope, frozen candidates, three independent
  reviewers with exact-ACCEPT counting, Foster editorial cycles, fresh re-review,
  delivery) and its review-and-deliver route. Catalog grows to 35 skills.
- Make companion-site Pages deployment a bootstrap standard: every scaffolded
  repository installs `pages.yml` pinned to the same released revision as the
  submodule; the owner still enables Pages with build type "GitHub Actions".
- Apply the standing licensing policy in the core: Apache-2.0 for code, CC BY 4.0
  for manuscripts, with `LICENSES.md` and `licenses/CC-BY-4.0.txt`.
- Container and local verification only: 24 tests pass, including routing, silent
  shadowing rejection, manuscript freeze and rename/case guards, site/link/source
  packaging, held-out prose, and session-ledger coverage. No manuscript build or
  scientific simulation is run by this release.
- Consumer adoption still requires a separate tested pin update in each paper.

## 0.2.0 — 2026-09-19

- Add 18 program, review, provenance, traceability and publication skills.
- Add a project manifest schema and standard-library conformance, read-only audit,
  manuscript-freeze, companion-site/link and immutable-source-package helpers.
- Add explicit-source session ledgers with deduplication and coverage limits,
  read-only editorial triage, and infrastructure-only paper scaffolding.
- Inherit shared routes when no local explicit route matches. Local overrides
  retain authority; consumer profiles do not need copied shared routes.
- Add immutable-action reusable workflows for conformance/process logs, sites,
  release packages and explicitly authorized manuscript builds. Frozen manifests
  prohibit manuscript builds; this release did not compile any paper.
- Test source protection, rename/case guards, schema/pin/path failures, source
  packages, held-out prose and synthetic session/commit windows.

Consumer adoption requires a separate tested pin update. Infrastructure evidence
is not scientific validation; hosted environment and licensing decisions remain
project-local and cannot be inferred from a core release.
