#!/usr/bin/env python3
"""Install (or check) the Preprint Preview VS Code extension on this machine.

    python3 .agent/shared/tools/preprint_site/install_vscode_extension.py           # package and install
    python3 .agent/shared/tools/preprint_site/install_vscode_extension.py --check   # exit 0 if current

The extension (vscode/ beside this script) starts a paper's live preview when a
paper repository opens and delivers questions asked in the preview to the agent
terminal or chat used last. It is installed once per machine, not per paper: it
activates in every workspace that holds this workflow core. Over VS Code Remote
(SSH, containers) it runs on the remote machine, so run this script there.

It is packaged as a .vsix (version = this core's VERSION) under
.agent-runtime/vscode/ and installed with the VS Code server's own CLI when one
is present (~/.vscode-server), otherwise with `code` on PATH. Reload the VS Code
window afterwards. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
CORE = TOOLS.parents[1]
SRC = TOOLS / "vscode"
PUBLISHER, NAME = "research-agent-workflows", "preprint-preview"
EXT_ID = f"{PUBLISHER}.{NAME}"
LEGACY = ["local.preview-ask-router"]          # the project-local prototype this replaces
FILES = ("package.json", "extension.js")
EXT_DIRS = [Path.home() / ".vscode-server" / "extensions", Path.home() / ".vscode" / "extensions"]


def version() -> str:
    return (CORE / "VERSION").read_text().strip()


def manifest() -> dict:
    m = json.loads((SRC / "package.json").read_text())
    m["version"] = version()
    return m


def installed() -> list[Path]:
    return [d for base in EXT_DIRS if base.is_dir() for d in sorted(base.glob(f"{EXT_ID}-*"))]


def current(d: Path) -> bool:
    try:
        installed_manifest = json.loads((d / "package.json").read_text())
        installed_manifest.pop("__metadata", None)        # added by VS Code on install
        return (installed_manifest == manifest()
                and (d / "extension.js").read_bytes() == (SRC / "extension.js").read_bytes())
    except (OSError, ValueError):
        return False


def package(out: Path) -> Path:
    m = manifest()
    vsix = out / f"{NAME}-{m['version']}.vsix"
    out.mkdir(parents=True, exist_ok=True)
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{NAME}" Version="{m['version']}" Publisher="{PUBLISHER}"/>
    <DisplayName>{m['displayName']}</DisplayName>
    <Description xml:space="preserve">{m['description']}</Description>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{m['engines']['vscode']}"/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace"/>
    </Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets>
</PackageManifest>"""
    types = ('<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension=".json" ContentType="application/json"/><Default Extension=".js" ContentType="application/javascript"/>'
             '<Default Extension=".vsixmanifest" ContentType="text/xml"/></Types>')
    with zipfile.ZipFile(vsix, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("extension.vsixmanifest", xml)
        z.writestr("[Content_Types].xml", types)
        z.writestr("extension/package.json", json.dumps(m, indent=2) + "\n")
        z.write(SRC / "extension.js", "extension/extension.js")
    return vsix


def cli(explicit: str | None) -> list[str]:
    if explicit:
        return [explicit]
    servers = sorted(Path.home().glob(".vscode-server/cli/servers/*/server/bin/code-server"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if servers:
        return [str(servers[0])]
    for name in ("code", "code-insiders", "codium"):
        if shutil.which(name):
            return [name]
    raise SystemExit("install_vscode_extension: no VS Code CLI found (no ~/.vscode-server and no `code` on PATH); "
                     "pass --cli PATH")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 0 if the installed extension is this version")
    ap.add_argument("--cli", help="VS Code CLI to install with (default: the VS Code server's, else `code`)")
    args = ap.parse_args()
    have = installed()
    if args.check:
        ok = any(current(d) for d in have)
        print(f"{EXT_ID} {version()}: " + ("installed" if ok else
              ("out of date: " + ", ".join(d.name for d in have) if have else "not installed")))
        return 0 if ok else 1
    root = Path(os.environ.get("PREPRINT_SITE_ROOT") or Path.cwd()).resolve()
    vsix = package(root / ".agent-runtime" / "vscode")
    code = cli(args.cli)
    for legacy in LEGACY:
        if any(base.is_dir() and any(base.glob(f"{legacy}-*")) for base in EXT_DIRS):
            subprocess.run([*code, "--uninstall-extension", legacy], check=False)
    res = subprocess.run([*code, "--install-extension", str(vsix), "--force"], capture_output=True, text=True)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode:
        return res.returncode
    print(f"installed {EXT_ID} {version()}; reload VS Code windows (Developer: Reload Window) to load it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
