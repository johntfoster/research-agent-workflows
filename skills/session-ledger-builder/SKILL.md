---
name: session-ledger-builder
description: "Recover and deduplicate repository-linked session provenance across explicitly named accessible harness stores and machines."
---

# Session Ledger Builder

1. Read the previous commit timestamp, target repository/worktrees, and the requested time window. Inventory explicitly available harness stores and named machines; do not search credential stores or presume every machine is accessible.

2. Run `python3 .agent/shared/tools/session_ledger.py --repo REPO --since ISO|--since-last-commit --auto`. Adapters (metadata only: cwd, timestamps, model and session ids, never message text): `claude-code` (`~/.claude/projects`), `codex` (`~/.codex/sessions`), `opencode` (`opencode.db` read-only plus legacy `storage/session`), `opencode-api` (the running server via `tools/opencode_api.py`; pass the directory), `openclaw` (`cli` runs `openclaw sessions --all-agents --json`, or a saved copy of that JSON; legacy `*/sessions/*.jsonl`). Add stores with `--store ADAPTER=PATH`. Sessions match by working directory against the repository, its Git worktrees, and every `--alias` (moved or renamed checkouts). `--remote HOST` runs the same script over SSH (`python3 -I -` on stdin) and merges its metadata. `--format fields` prints the `AI model(s):` and `AI session(s):` lines for a commit message. The legacy `--source HARNESS=PATH` JSON/JSONL scan remains available.

3. OpenClaw sessions without a recorded working directory (most top-level chats) do not match; check them through the provider's session tools and list them as a gap otherwise. Use provider session tools or authorized remote reads for stores outside the adapters. Convert only necessary visible messages to an ignored runtime transcript; exclude hidden reasoning and credentials.

4. Migrated copies (same harness and session id) are merged. Deduplicate mirrored visible conversations using the legacy ledger's message digest, and inspect inherited transcripts for overlapping ranges. Do not merge unrelated sessions merely because they share a model.

5. Store the ledger under `.agent-runtime/commit/`. Report inaccessible stores and hosts, uncertain timestamps, unrecognized formats and coverage bounds. A zero-entry ledger is incomplete evidence, not proof that no agent work occurred.
