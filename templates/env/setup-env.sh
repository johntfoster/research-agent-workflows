#!/usr/bin/env bash
# Build this repository's environment from its own declaration files:
#   environment.yml   Python and the scientific stack (conda-forge)
#   conda-lock.yml    optional multi-platform lock (linux-64, linux-aarch64); preferred when present
#   moose-stack.yml   MOOSE projects only; built by scripts/setup-moose.sh (project-owned)
# The same script runs on a workstation, on Krige and in the devcontainer/Codespace.
#
#   bash scripts/setup-env.sh [ROOT]
#
# Environment: RESEARCH_ENV_PREFIX (default ROOT/.agent-runtime/env) and MINIFORGE_ROOT
# (default ROOT/.agent-runtime/miniforge; an existing conda/mamba on PATH is reused).
# Generated from .agent/shared/templates/env (research-agent-workflows); edit freely.
set -euo pipefail
ROOT=$(cd "${1:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}" && pwd)
PREFIX=${RESEARCH_ENV_PREFIX:-$ROOT/.agent-runtime/env}
MINIFORGE=${MINIFORGE_ROOT:-$ROOT/.agent-runtime/miniforge}
MINIFORGE_VERSION=26.9.4-2
CONDA_LOCK_VERSION=3.0.4

declare -A MINIFORGE_SHA256=(
  [x86_64]=bbaf16b3897da24c4be50315934ba74848f617b4495982841d6a0a60e0edbbdf
  [aarch64]=1adf18b530e4ffb00886ce6d5bd2eb1fa6311d2f14709b13bd154d8cd98d94c8
)

conda_bin() {
  if [[ -x "$MINIFORGE/bin/mamba" ]]; then echo "$MINIFORGE/bin/mamba"; return; fi
  if command -v mamba >/dev/null; then command -v mamba; return; fi
  local arch; arch=$(uname -m); [[ $arch == arm64 ]] && arch=aarch64
  local sha=${MINIFORGE_SHA256[$arch]:?unsupported architecture $arch}
  local installer; installer=$(mktemp --suffix=.sh)
  curl -fsSL --retry 3 -o "$installer" \
    "https://github.com/conda-forge/miniforge/releases/download/$MINIFORGE_VERSION/Miniforge3-Linux-$arch.sh"
  echo "$sha  $installer" | sha256sum -c --quiet -
  bash "$installer" -b -p "$MINIFORGE" >/dev/null
  rm -f "$installer"
  echo "$MINIFORGE/bin/mamba"
}

if [[ -f "$ROOT/environment.yml" || -f "$ROOT/conda-lock.yml" ]]; then
  MAMBA=$(conda_bin)
  if [[ -f "$ROOT/conda-lock.yml" ]]; then
    "$MAMBA" install -y -n base -c conda-forge "conda-lock=$CONDA_LOCK_VERSION" >/dev/null
    "$(dirname "$MAMBA")/conda-lock" install --mamba -p "$PREFIX" "$ROOT/conda-lock.yml"
  else
    echo "setup-env: no conda-lock.yml; solving environment.yml (unlocked)" >&2
    if [[ -d "$PREFIX/conda-meta" ]]; then
      "$MAMBA" env update -y -p "$PREFIX" -f "$ROOT/environment.yml" --prune
    else
      "$MAMBA" env create -y -p "$PREFIX" -f "$ROOT/environment.yml"
    fi
  fi
  [[ -f "$ROOT/requirements.txt" ]] && "$PREFIX/bin/python" -m pip install -q -r "$ROOT/requirements.txt"
  echo "setup-env: Python environment ready at $PREFIX"
fi

if [[ -f "$ROOT/moose-stack.yml" ]]; then
  if [[ -x "$ROOT/scripts/setup-moose.sh" ]]; then
    RESEARCH_ENV_PREFIX=$PREFIX bash "$ROOT/scripts/setup-moose.sh" "$ROOT"
  else
    echo "setup-env: moose-stack.yml present but scripts/setup-moose.sh is missing" >&2
    exit 1
  fi
fi
