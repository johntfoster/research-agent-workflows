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


def render(template: str, project: str) -> str:
    return (TEMPLATES / template).read_text().replace('__PROJECT__', project)


def project_name(root: Path) -> str:
    """research-project.yml's id (stable across worktrees), else the directory name."""
    try:
        return str(json.loads((root / 'research-project.yml').read_text())['id'])
    except (OSError, ValueError, KeyError, TypeError):
        return root.name


def install(root: Path, check: bool, force: bool, project: str | None = None) -> dict:
    project = project or project_name(root)
    if check and force:
        raise ValueError('--check and --force are exclusive')
    created, replaced, differs = [], [], []
    for rel, template in {**MANAGED, **SEEDED}.items():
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
