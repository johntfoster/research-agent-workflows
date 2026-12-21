#!/usr/bin/env python3
"""Install the shared OpenCode desktop GUI plugins on the machine that runs OpenCode Desktop.

OpenCode Desktop runs GUI plugins only from its own machine (its local server's config,
~/.config/opencode/plugins and its data folders). A plugin listed in a paper's
opencode.json on a remote OpenCode server shows as "not loaded" there. Run this where the
desktop app runs, or with --host to copy over SSH:

    python3 .agent/shared/tools/install_desktop_plugins.py               # this machine
    python3 .agent/shared/tools/install_desktop_plugins.py --host laptop  # over ssh/scp
    python3 .agent/shared/tools/install_desktop_plugins.py --check [--host laptop]

Each folder of opencode-plugins/ is copied to ~/.config/opencode/plugins/<name>/ (only its
plugin.toml, *.js and *.json files). Then reload the plugin in Settings > Extensions >
Plugins, or restart the app, and approve it when asked. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "opencode-plugins"
DEST = ".config/opencode/plugins"


def plugin_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and (p.name == "plugin.toml" or p.suffix in (".js", ".json")))


def plugins() -> dict[str, list[Path]]:
    return {d.name: plugin_files(d) for d in sorted(SOURCE.iterdir())
            if d.is_dir() and (d / "plugin.toml").is_file()}


def digest(paths: list[Path]) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def remote_digest(host: str, name: str) -> dict[str, str]:
    res = subprocess.run(["ssh", "-o", "BatchMode=yes", host,
                          f"cd ~/{DEST}/{name} 2>/dev/null && sha256sum *"],
                         capture_output=True, text=True)
    return {line.split()[1]: line.split()[0] for line in res.stdout.splitlines() if len(line.split()) == 2}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", help="SSH host that runs OpenCode Desktop (default: this machine)")
    ap.add_argument("--check", action="store_true", help="report whether the installed copies are current")
    args = ap.parse_args()
    stale = []
    for name, files in plugins().items():
        want = digest(files)
        if args.host:
            have = remote_digest(args.host, name)
        else:
            d = Path.home() / DEST / name
            have = digest(plugin_files(d)) if d.is_dir() else {}
        current = all(have.get(k) == v for k, v in want.items())
        if args.check:
            print(f"{name}: {'current' if current else 'missing or out of date'}")
            stale += [] if current else [name]
            continue
        if current:
            print(f"{name}: already current")
            continue
        if args.host:
            subprocess.run(["ssh", "-o", "BatchMode=yes", args.host, f"mkdir -p ~/{DEST}/{name}"], check=True)
            subprocess.run(["scp", "-q", "-o", "BatchMode=yes", *map(str, files),
                            f"{args.host}:{DEST}/{name}/"], check=True)
        else:
            d = Path.home() / DEST / name
            d.mkdir(parents=True, exist_ok=True)
            for f in files:
                shutil.copy2(f, d / f.name)
        print(f"{name}: installed in {(args.host + ':') if args.host else ''}~/{DEST}/{name}; "
              "reload it in Settings > Extensions > Plugins")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
