#!/usr/bin/env bash
# Attach the image's environment to the editable checkout and wire up OpenCode.
# Generated from .agent/shared/templates/devcontainer (research-agent-workflows).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
mkdir -p .agent-runtime
exec > >(tee .agent-runtime/codespace-setup.log) 2>&1
git submodule sync --recursive
git submodule update --init --recursive
[[ -d .githooks ]] && git config core.hooksPath .githooks
python3 .agent/shared/tools/sync_agent_workflows.py
# Project-specific steps (builds, data) belong in this optional, repository-owned script.
[[ -f .devcontainer/post-create.local.sh ]] && bash .devcontainer/post-create.local.sh
opencode --version
cat <<'EOF'

Ready. Use OpenCode as the agent:
  opencode                      terminal UI in this checkout
  OPENCODE_SERVER_PASSWORD=... opencode serve --hostname 127.0.0.1 --port 4096
                                web UI on the forwarded port 4096 (keep the port private)
Add your own model provider key as a Codespaces secret (for example ANTHROPIC_API_KEY);
no provider is configured by default.
Live preview with Ask -> OpenCode:
  python3 .agent/shared/tools/preprint_site/start_preview.py
EOF
