#!/usr/bin/env bash
# Install a pinned OpenCode 2.x CLI from its official npm package, verifying the
# registry's sha512 integrity. Usage: install-opencode.sh [VERSION] [BIN_DIR]
#
# Source: https://registry.npmjs.org/@opencode/cli-linux-<arch>/-/cli-linux-<arch>-<version>.tgz,
# the same tarball the official installer (https://opencode.ai/v2/install --version X)
# downloads. Checksums are the hex form of the npm "dist.integrity" values.
# Generated from .agent/shared/templates/devcontainer (research-agent-workflows).
set -euo pipefail
version=${1:-2.6.5}
bindir=${2:-/usr/local/bin}

case "$(uname -m)" in
  x86_64|amd64) target=linux-x64 ;;
  aarch64|arm64) target=linux-arm64 ;;
  *) echo "install-opencode: unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac

declare -A SHA512=(
  [2.6.5/linux-x64]=e41b09907b31286f24351bdceafb4d2c06f5ab9118b4941b44a0bb5da493a6e56698a83cfbcc53c8193f9035e73a81447758a1ca7df84b4da64605b39a09fdc6
  [2.6.5/linux-arm64]=26cd0ff050b3f99dbb2d647149c9ee5a85ef7c5fb84428f4645dfa3e55cb7b17b17d2bc3f176993c151f3bee746c5e9d5b7f3711d95cbcd74a0937b508394b84
)
want=${SHA512[$version/$target]:-}
if [[ -z "$want" ]]; then
  echo "install-opencode: no recorded checksum for $version/$target; add it from" >&2
  echo "  npm view @opencode/cli-$target@$version dist.integrity" >&2
  exit 1
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
url="https://registry.npmjs.org/@opencode/cli-$target/-/cli-$target-$version.tgz"
curl -fsSL --retry 3 -o "$tmp/cli.tgz" "$url"
echo "$want  $tmp/cli.tgz" | sha512sum -c --quiet -
tar -xzf "$tmp/cli.tgz" -C "$tmp" package/bin/opencode
install -m 0755 "$tmp/package/bin/opencode" "$bindir/opencode"
"$bindir/opencode" --version
