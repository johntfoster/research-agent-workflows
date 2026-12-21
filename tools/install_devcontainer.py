#!/usr/bin/env python3
"""Install the shared devcontainer template (pinned OpenCode 2.x) into a paper repository.

    python3 .agent/shared/tools/install_devcontainer.py            # add missing files
    python3 .agent/shared/tools/install_devcontainer.py --check    # exit 1 if template files differ
    python3 .agent/shared/tools/install_devcontainer.py --force    # also replace changed template files

Writes .devcontainer/{Dockerfile,devcontainer.json,post-create.sh,install-opencode.sh},
the CI workflow .github/workflows/environment.yml (builds that container and runs the
shared checks plus an optional scripts/ci-tests.sh inside it) and, only when
missing, scripts/setup-env.sh and a minimal environment.yml. The container is built from those repository files; project-specific post-create steps
go in .devcontainer/post-create.local.sh, which this tool never touches.

A repository whose container is its own (for example one built on a prebuilt
numerical image) declares in research-project.yml

    "devcontainer": {"managed": false, "reason": "..."}

and this tool then manages only .github/workflows/environment.yml, which builds
whatever .devcontainer the repository has; the .devcontainer files and the seeded
setup files are neither written nor checked.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

CORE = Path(__file__).resolve().parents[1]
TEMPLATES = CORE / 'templates'
MANAGED = {
    '.devcontainer/Dockerfile': 'devcontainer/Dockerfile',
    '.devcontainer/devcontainer.json': 'devcontainer/devcontainer.json',
    '.devcontainer/post-create.sh': 'devcontainer/post-create.sh',
    '.devcontainer/install-opencode.sh': 'devcontainer/install-opencode.sh',
    '.github/workflows/environment.yml': 'workflows/environment.yml',
}
SEEDED = {   # created once, then owned by the repository
    'scripts/setup-env.sh': 'env/setup-env.sh',
    'environment.yml': 'env/environment.yml',
}
ALWAYS = ('.github/workflows/environment.yml',)   # managed even when the container is not


def render(template: str, project: str) -> str:
    return (TEMPLATES / template).read_text().replace('__PROJECT__', project)


def manifest(root: Path) -> dict:
    try:
        data = json.loads((root / 'research-project.yml').read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def project_name(root: Path) -> str:
    """research-project.yml's id (stable across worktrees), else the directory name."""
    name = manifest(root).get('id')
    return str(name) if name else root.name


def validate_devcontainer(block) -> list[str]:
    """Errors in research-project.yml's optional devcontainer block."""
    if not isinstance(block, dict):
        return ['must be an object']
    errors = [f'unknown key {k}' for k in block if k not in ('managed', 'reason')]
    if type(block.get('managed', True)) is not bool:
        errors.append('managed must be boolean')
    if block.get('managed', True) is False and not (isinstance(block.get('reason'), str)
                                                     and block['reason'].strip()):
        errors.append('managed: false needs a nonempty reason')
    return errors


def container_managed(root: Path) -> bool:
    block = manifest(root).get('devcontainer', {})
    if validate_devcontainer(block):
        raise ValueError('research-project.yml devcontainer: ' + '; '.join(validate_devcontainer(block)))
    return block.get('managed', True)


def install(root: Path, check: bool, force: bool, project: str | None = None) -> dict:
    project = project or project_name(root)
    if check and force:
        raise ValueError('--check and --force are exclusive')
    created, replaced, differs = [], [], []
    files = {**MANAGED, **SEEDED}
    if not container_managed(root):
        files = {rel: t for rel, t in files.items() if rel in ALWAYS}
    for rel, template in files.items():
        path, text = root / rel, render(template, project)
        if path.exists():
            if rel in SEEDED or path.read_text() == text:
                continue
            differs.append(rel)
            if not force:
                continue
            replaced.append(rel)
        else:
            created.append(rel)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            if rel.endswith('.sh'):
                path.chmod(0o755)
    return {'created': created if not check else [], 'missing': created if check else [],
            'replaced': replaced, 'differs': [d for d in differs if d not in replaced]}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--check', action='store_true')
    p.add_argument('--force', action='store_true')
    p.add_argument('--project', help='container name (default: research-project.yml id, else the directory name)')
    args = p.parse_args()
    try:
        top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], check=True, capture_output=True, text=True)
        report = install(Path(top.stdout.strip()), args.check, args.force, args.project)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'install-devcontainer: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(args.check and bool(report['missing'] or report['differs']))


if __name__ == '__main__':
    raise SystemExit(main())
