#!/usr/bin/env python3
"""Check a paper repository against the shared content layout (LAYOUT.md).

    python3 .agent/shared/tools/check_layout.py            # report
    python3 .agent/shared/tools/check_layout.py --check    # exit 1 on any finding
    python3 .agent/shared/tools/check_layout.py --json

Inspects tracked files plus untracked files that are not ignored. Reports
  * top-level entries that are neither standard nor declared in the project's
    research-project.yml "layout.allow";
  * tracked files under agent-only paths (reviews, tasks, working notes,
    superseded run directories, ...), which belong in git history, not on main;
  * files under validation/ that nothing cites: no provenance record, paper
    source, site source, test, Makefile or code path names the file or one of
    its parent directories, and no "layout.validation_allow" pattern covers it.
Standard library only, so it runs before any project environment exists.
"""
from __future__ import annotations

import argparse
from fnmatch import fnmatch
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys

# Content directories: name -> purpose (LAYOUT.md documents each).
CONTENT_DIRS = {
    'paper': 'manuscript sources only (main.tex, sections, defs, generated macros/tables)',
    'src': 'the project code (or a declared package directory, layout.code)',
    'experiments': 'run configurations and drivers for the studies the paper reports',
    'validation': 'results the paper cites, each named by a provenance entry; validation/scripts holds their drivers',
    'tests': 'automated tests',
    'site': 'companion-website sources',
    'submission': 'journal submission material (cover letter, highlights, forms)',
    'figures': 'figure sources and the generated figures the manuscript includes',
    'examples': 'runnable, user-facing examples',
    'docs': 'user-facing documentation linked from README, the paper or the site',
    'scripts': 'project build and analysis scripts invoked by the Makefile or CI',
    'tools': 'repository tooling (agentctl link, packaging, provisioning)',
    'provenance': 'execution environment, AI-use and export records',
    'references': 'bibliography source material and source checks',
    'data': 'small input data the code reads',
    'licenses': 'third-party license texts',
}
# Infrastructure installed by the bootstrap scaffold or the shared workflow.
INFRASTRUCTURE = {
    '.agent': 'pinned shared workflow submodule',
    'agent_local': 'project-specific skills',
    '.devcontainer': 'template-managed development container',
    '.github': 'CI workflows',
    '.githooks': 'versioned commit hooks',
    '.gitignore': 'git', '.gitattributes': 'git', '.gitmodules': 'git',
    '.dockerignore': 'container build context',
    'AGENTS.md': 'paper authority for agents',
    'agent-profile.json': 'routed skills and checks',
    'research-project.yml': 'project manifest',
    'opencode.json': 'OpenCode configuration',
    'SITE_GOAL.md': 'companion-site goal read by the shared site audit',
}
# Standard root files (glob patterns).
ROOT_FILES = {
    'README*': 'project overview', 'LICENSE*': 'license', 'LICENSES.md': 'license inventory',
    'CITATION.cff': 'citation metadata', 'CHANGELOG*': 'release notes', 'Makefile': 'build entry points',
    'environment.yml': 'conda environment', 'conda-lock.yml': 'locked environment',
    'moose-stack.yml': 'MOOSE environment', 'requirements*.txt': 'pip requirements',
    'pyproject.toml': 'Python packaging', 'setup.cfg': 'Python packaging', 'setup.py': 'Python packaging',
    '.latexmkrc': 'LaTeX build', '*.bib': 'bibliography', '.python-version': 'Python version',
    '.editorconfig': 'editor settings', '.pre-commit-config.yaml': 'pre-commit hooks',
}
# Paths whose tracked files never belong on main.
AGENT_ONLY = (
    'reviews/', 'review/', 'tasks/', 'notes/', 'working-notes/', 'scratch/', 'tmp/',
    '.agent-runtime/', 'archive/', 'archived/', 'validation/history/',
    'validation/candidates/', 'validation/exploratory/', 'validation/scratch/',
)
# Files that may cite validation results.
CITING_DIRS = ('paper', 'site', 'tests', 'provenance', 'scripts', 'tools', 'src',
               'experiments', 'examples', 'validation/scripts')
CITING_FILES = ('Makefile', 'validation/provenance.yml', 'validation/provenance.json')
VALIDATION_EXEMPT = ('validation/scripts/*', 'validation/provenance.*', 'validation/README*')
TEXT_SUFFIXES = {'.py', '.tex', '.md', '.json', '.yml', '.yaml', '.toml', '.txt', '.sh', '.in',
                 '.html', '.js', '.cfg', '.bib', '.csv', ''}


def git_files(root: Path) -> list[str]:
    out = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                         cwd=root, check=True, capture_output=True).stdout
    return sorted({f for f in out.decode().split('\0') if f})


def tracked(root: Path) -> set[str]:
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=root, check=True, capture_output=True).stdout
    return {f for f in out.decode().split('\0') if f}


def load_layout(root: Path) -> dict:
    try:
        manifest = json.loads((root / 'research-project.yml').read_text())
    except (OSError, ValueError):
        return {}
    layout = manifest.get('layout') or {}
    errors = validate_layout(layout)
    if errors:
        raise ValueError('research-project.yml layout: ' + '; '.join(errors))
    return layout


def validate_layout(layout) -> list[str]:
    if not isinstance(layout, dict):
        return ['must be an object']
    errors = [f'unknown key {k}' for k in layout if k not in ('code', 'allow', 'validation_allow')]
    code = layout.get('code', [])
    if not isinstance(code, list) or not all(isinstance(c, str) and c and '/' not in c for c in code):
        errors.append('code must be a list of top-level directory names')
    for key in ('allow', 'validation_allow'):
        value = layout.get(key, {})
        if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                                  for k, v in value.items()):
            errors.append(f'{key} must map each path or pattern to a nonempty reason')
    return errors


def standard_entry(name: str, code: list[str]) -> bool:
    return (name in CONTENT_DIRS or name in INFRASTRUCTURE or name in code
            or any(fnmatch(name, p) for p in ROOT_FILES))


def citing_text(root: Path, files: list[str], code: list[str]) -> str:
    prefixes = tuple(d + '/' for d in CITING_DIRS + tuple(code))
    chunks = []
    for f in files:
        if f not in CITING_FILES and not f.startswith(prefixes):
            continue
        path = root / f
        if PurePosixPath(f).suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        try:
            chunks.append(path.read_text(errors='ignore'))
        except OSError:
            continue
    return '\n'.join(chunks)


def cited(path: str, text: str) -> bool:
    parts = path.split('/')
    for i in range(len(parts), 1, -1):
        prefix = '/'.join(parts[:i])
        if i == len(parts):
            if prefix in text:
                return True
        elif prefix + '/' in text or f'{prefix}"' in text or f"{prefix}'" in text or f'{prefix}`' in text:
            return True
    return False


def check(root: Path) -> dict:
    layout = load_layout(root)
    code = layout.get('code', [])
    allow = layout.get('allow', {})
    validation_allow = layout.get('validation_allow', {})
    files = git_files(root)
    in_git = tracked(root)
    top = sorted({f.split('/', 1)[0] for f in files})
    unknown = [t for t in top if not standard_entry(t, code) and t not in allow]
    agent_only = [f for f in sorted(in_git) if any(f.startswith(p) for p in AGENT_ONLY)]
    text = citing_text(root, files, code)
    uncited = []
    for f in files:
        if not f.startswith('validation/') or any(fnmatch(f, p) for p in VALIDATION_EXEMPT):
            continue
        if any(f.startswith(p) for p in AGENT_ONLY):
            continue
        if any(fnmatch(f, p) or f.startswith(p.rstrip('/') + '/') for p in validation_allow):
            continue
        if not cited(f, text):
            uncited.append(f)
    stale_allow = [a for a in allow if a not in top]
    return {'unknown_top_level': unknown, 'agent_only_tracked': agent_only,
            'uncited_validation': uncited, 'unused_allowances': stale_allow}


def findings(report: dict) -> int:
    return sum(len(v) for v in report.values())


def print_report(report: dict) -> None:
    labels = {'unknown_top_level': 'unknown top-level entry (move it, or declare it in layout.allow)',
              'agent_only_tracked': 'tracked agent-only file (remove from main; history keeps it)',
              'uncited_validation': 'validation file nothing cites (add provenance, remove, or layout.validation_allow)',
              'unused_allowances': 'layout.allow entry with no matching top-level path'}
    for key, label in labels.items():
        items = report[key]
        if items:
            print(f'{label}: {len(items)}')
            for item in items[:40]:
                print(f'  {item}')
            if len(items) > 40:
                print(f'  ... {len(items) - 40} more')
    if not findings(report):
        print('layout: conforms to LAYOUT.md')


def repository_root() -> Path:
    top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], check=True, capture_output=True, text=True)
    return Path(top.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--check', action='store_true', help='exit 1 when anything is reported')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    try:
        report = check(repository_root())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'check-layout: {exc}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return int(args.check and findings(report) > 0)


if __name__ == '__main__':
    raise SystemExit(main())
