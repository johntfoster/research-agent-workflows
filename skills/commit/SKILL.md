---
name: commit
description: Create requested Git commits with a sanitized cross-session development narrative and the repository Git hooks, then push them to GitHub and redeploy the paper's companion site. Use for every request to commit, checkpoint, or record changes in Git, including a commit requested alongside other work. Reading existing commits alone does not authorize a new commit.
---

# Commit

This is the repository's commit workflow. The agent synthesizes the chat
history; Git hooks update the AI disclosure and validate the message. Hooks
cannot recover or summarize conversations themselves.

## Prepare the change and narrative

1. Read `AGENTS.md` and check `git status --short`, the staged diff, and
   `git log -1 --format=fuller`. Complete the authorized work and its focused
   checks before committing. Preserve unrelated changes and respect the
   requested commit scope. Never rewrite published history or force-push.
2. Use the previous commit's timestamp as the history-window boundary. First
   index the window (metadata only: cwd, timestamps, model and session ids):

   ```sh
   python3 .agent/shared/tools/session_ledger.py --repo . --since-last-commit \
     --auto [--alias OLD_REPO_PATH ...] [--remote HOST ...] --format fields \
     > .agent-runtime/commit/ledger-fields.txt
   ```

   `--auto` covers Claude Code, Codex, OpenCode and OpenClaw on this machine;
   `--alias` adds moved or renamed checkout paths (worktrees are found
   automatically); `--remote` runs the same indexer over SSH on other machines
   the author named. Use its `AI model(s):` and `AI session(s):` lines in
   the Summary, adding this session if missing; never drop a model the ledger
   found. Report limitations it lists (unreachable hosts, unreadable stores). Read
   relevant messages from this conversation and available OpenCode, OpenClaw
   or other session stores. Prefer repository/worktree matches;
   include sessions that began earlier but contain messages in this window.
   Deduplicate inherited transcripts. Use available remote-session access only
   within existing authorization. Do not inspect credential stores.
3. Synthesize decisions, reasons, alternatives, failed approaches, and remaining
   work from all recoverable relevant sessions. Distinguish prior verification
   records from checks run now. Describe carried-over work using its diff and
   evidence. Explicitly identify unavailable histories rather than inventing
   them. Keep raw extracts under `.agent-runtime/commit/` and out of Git.
4. Write the message body first, with substantive content under these headings
   in this exact order: `Summary`, `What changed & why`, `Alternatives considered`,
   `Dead ends & backtracks`, `Open questions`, `Next steps`. Then prepend a concise
   header describing the same final change. Under `Summary`, include nonempty
   `AI model(s):` and `AI session(s):` fields. Record the model names and
   sanitized, non-secret session identifiers for every contributing session;
   do not substitute unknown, unavailable, or placeholder values. Sanitize
   credentials, personal details, and private conversation content; record
   technical reasoning, not a transcript. Use repository-relative paths in the
   narrative.
5. Save the exact message in `.agent-runtime/commit/message.txt`. Stage only the
   intended source, instructions, tests, reference data, and publication assets.
   Inspect `git diff --cached`, including newly added files. Keep generated
   manuscript build output outside Git unless local instructions say otherwise.

## Commit through the hooks

From the repository root, run:

```sh
.agent/shared/skills/commit/scripts/commit.sh .agent-runtime/commit/message.txt
```

The helper validates the narrative and staged whitespace before committing,
installs the paper's tracked hooks when present, and invokes ordinary
`git commit --file`. It exports the message path, so the pre-commit hook's
`ai_disclosure.py --hook` reads this commit's `AI model(s):` line and adds any
new model to `provenance/ai-use.yml` and the generated statement in the same
commit. Paper-local hooks may also update disclosure files.

Never use `--no-verify`, disable hooks, or fall through to a commit after a
failed check. Resolve a failure within the authorized scope and rerun; explain
any blocker that remains. Existing commit authorization also covers ordinary
hook installation and scoped staging, subject to the environment's permissions.

After success, inspect `git show --stat --oneline HEAD` and `git status --short`.

## Push and redeploy

Every commit made with this skill is pushed, and the paper's companion site is
redeployed; the author's commit request authorizes both.

1. **Submodules first.** If the commit moves a submodule pin (for example
   `.agent/shared`) to a commit that is not on its remote, push that
   submodule commit first, so the paper never points at an unpublished commit.
   A workflow-core commit goes through this same skill inside the submodule.
2. **Push.** `git push origin HEAD:<upstream branch>` (the branch's upstream;
   for a branch without one, `git push -u origin HEAD`). Never force. If the
   push is rejected because the remote moved, fetch and report the divergence;
   do not rebase or merge without the author's word.
3. **Redeploy.** A paper's site workflow (`.github/workflows/pages.yml`, which
   calls the core's `research-site.yml`) deploys on every push to `main`.
   After pushing `main`, confirm the run started and follow it to the end
   (`gh run list --workflow pages.yml --branch main --limit 1`, then
   `gh run watch <id> --exit-status`); if no run started, trigger one with
   `gh workflow run pages.yml --ref main`. A push to another branch does not
   deploy: say so. A repository without a site workflow (such as the workflow
   core) has nothing to redeploy. If `gh` is unavailable or unauthenticated,
   report the push and give the Actions URL instead.
4. **Pins in the site workflow.** `pages.yml` names `research-site.yml` at a
   core commit; when the commit moves the `.agent/shared` pin, update that
   commit hash to the new pin in the same commit.

Report the commit hash, validation outcome, push result, deploy run (URL and
outcome), and any intentionally uncommitted work. A request to prepare a
message or review a diff stops before committing.
