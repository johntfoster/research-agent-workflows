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
# Set RESEARCH_ENV_STORE to opt in to immutable shared prefixes. Misses on
# the research host require Slurm. RESEARCH_ENV_COMPILER identifies a non-default
# toolchain. A MOOSE builder must install a self-contained base at
# RESEARCH_MOOSE_PREFIX, not include project-specific objects in that prefix.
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

build_python() {
  MAMBA=$(conda_bin)
  if [[ -f "$ROOT/conda-lock.yml" ]]; then
    mkdir -p "$MINIFORGE"
    if [[ ! -x "$MINIFORGE/lock-tools/bin/conda-lock" ]]; then
      "$MAMBA" create -y -p "$MINIFORGE/lock-tools" -c conda-forge "conda-lock=$CONDA_LOCK_VERSION" >/dev/null
    fi
    CONDA_EXE="$(dirname "$MAMBA")/conda" "$MINIFORGE/lock-tools/bin/conda-lock" install --conda "$(dirname "$MAMBA")/conda" -p "$PREFIX" "$ROOT/conda-lock.yml"
  else
    echo "setup-env: no conda-lock.yml; solving environment.yml (unlocked)" >&2
    if [[ -d "$PREFIX/conda-meta" ]]; then
      "$MAMBA" env update -y -p "$PREFIX" -f "$ROOT/environment.yml" --prune
    else
      "$MAMBA" env create -y -p "$PREFIX" -f "$ROOT/environment.yml"
    fi
  fi
  if [[ -f "$ROOT/requirements.txt" ]]; then
    "$PREFIX/bin/python" -m pip install -q -r "$ROOT/requirements.txt"
  fi
}

# Store entries live at their final prefixes: Conda and native toolchains may
# embed absolute paths. An interrupted entry stays quarantined for inspection.
cached() (
  kind=$1 declaration=$2 target=$3 builder=$4
  compiler=${RESEARCH_ENV_COMPILER:-$(cc --version | sed -n '1p')}
  arch=$(uname -m)
  key=$({ printf 'research-env-v1\0%s\0%s\0%s\0' "$kind" "$arch" "$compiler"; sed 's/\r$//' "$declaration"; } | sha256sum | cut -d ' ' -f 1)
  store=$(realpath -m -- "$RESEARCH_ENV_STORE")
  entry=$store/$kind/$key
  mkdir -p "$entry/refs" "$(dirname "$target")"
  exec 9>"$entry/lock"
  flock 9
  if [[ -e "$target" || -L "$target" ]]; then
    [[ -L "$target" && $(readlink "$target") == "$entry/prefix" ]] || {
      echo "setup-env: refusing to replace $target" >&2; exit 1;
    }
  fi
  if [[ ! -f "$entry/ready" ]]; then
    [[ -n ${SLURM_JOB_ID:-} ]] || {
      echo "setup-env: schedule the cache miss as a Slurm environment build" >&2; exit 1;
    }
    [[ ! -e "$entry/prefix" ]] || {
      echo "setup-env: incomplete entry $entry; inspect before retry" >&2; exit 1;
    }
    cp -- "$declaration" "$entry/declaration"
    printf '%s\n%s\n' "$arch" "$compiler" > "$entry/platform"
    echo "setup-env: build $kind $key"
    PREFIX=$entry/prefix "$builder"
    [[ -d "$entry/prefix" ]] || exit 1
    touch "$entry/ready"
  else
    [[ -d "$entry/prefix" ]] || exit 1
    echo "setup-env: reuse $kind $key"
  fi
  [[ -L "$target" ]] || ln -sT -- "$entry/prefix" "$target"
  ref=$(printf '%s' "$target" | sha256sum | cut -d ' ' -f1)
  printf '%s\n' "$target" > "$entry/refs/$ref"
)

if [[ -f "$ROOT/environment.yml" || -f "$ROOT/conda-lock.yml" ]]; then
  if [[ -n ${RESEARCH_ENV_STORE:-} ]]; then
    [[ -f "$ROOT/conda-lock.yml" && ! -f "$ROOT/requirements.txt" ]] || {
      echo "setup-env: shared Python environments require a lock covering all dependencies" >&2; exit 1;
    }
    cached python "$ROOT/conda-lock.yml" "$(realpath -ms -- "$PREFIX")" build_python
  else
    build_python
  fi
  echo "setup-env: Python environment ready at $PREFIX"
fi


PYTHON_PREFIX=$PREFIX
build_moose() {
  RESEARCH_MOOSE_PREFIX=$PREFIX RESEARCH_ENV_PREFIX=$PYTHON_PREFIX bash "$ROOT/scripts/setup-moose.sh" "$ROOT"
}

if [[ -f "$ROOT/moose-stack.yml" ]]; then
  if [[ -x "$ROOT/scripts/setup-moose.sh" ]]; then
    MOOSE_PREFIX=${RESEARCH_MOOSE_PREFIX:-$ROOT/.agent-runtime/moose-stack}
    if [[ -n ${RESEARCH_ENV_STORE:-} ]]; then
      cached moose "$ROOT/moose-stack.yml" "$(realpath -ms -- "$MOOSE_PREFIX")" build_moose
    else
      PREFIX=$MOOSE_PREFIX build_moose
    fi
  else
    echo "setup-env: moose-stack.yml present but scripts/setup-moose.sh is missing" >&2
    exit 1
  fi
fi
