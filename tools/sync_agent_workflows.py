#!/usr/bin/env python3
"""Install/check the full pinned skill catalog without scientific provisioning."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

CORE = Path(__file__).resolve().parents[1]
START = '<!-- shared-research-workflow:start -->'
END = '<!-- shared-research-workflow:end -->'
BRIDGE = f'''{START}
## Shared research workflow

Read this repository's `AGENTS.md` and `.agent/shared/AGENTS.shared.md`.
Local scientific scope, source authority, author decisions and acceptance rules
remain controlling. Shared skills are canonical in `.agent/shared/skills/`;
project-specific skills remain in `agent_local/skills/`.
Route substantive work with `python3 .agent/shared/tools/agentctl route "<task>"`.
Use the four conditional collaboration checkpoints in `AGENTS.shared.md` when
resuming, applying author corrections, diagnosing numerics or repeating reviews.
After cloning and initializing the pinned submodule, run
`python3 .agent/shared/tools/sync_agent_workflows.py`; use `--check` to audit.
Installation does not authorize manuscript edits, simulations or publication.
{END}'''
BRIDGES = ('AGENTS.md', 'CLAUDE.md', 'GEMINI.md', '.github/copilot-instructions.md')


# Claude Code hooks that deliver questions asked in the live preview (preprint_site/ask_router.py,
# ask_inbox.py). Managed in .claude/settings.json of papers with a preprint site; other hooks are kept.
_T = '"$CLAUDE_PROJECT_DIR/.agent/shared/tools/preprint_site/'
_WAIT = {'type': 'command', 'command': f'python3 {_T}ask_router.py" --wait', 'asyncRewake': True, 'timeout': 86400}
PREVIEW_HOOKS = {
    'SessionStart': [{'hooks': [_WAIT]}],
    'UserPromptSubmit': [{'hooks': [{'type': 'command', 'command': f'python3 {_T}ask_inbox.py" --hook', 'timeout': 10},
                                    _WAIT]}],
    'Stop': [{'hooks': [_WAIT]}],
    'SessionEnd': [{'hooks': [{'type': 'command', 'command': f'python3 {_T}ask_router.py" --end', 'timeout': 10}]}],
}
MANAGED_HOOK_MARKS = ('tools/preprint_site/ask_', 'preview_ask_router.py')


def merge_hooks(settings: dict, install: bool) -> dict:
    """settings with the managed preview hooks replaced (install) or removed; other hooks unchanged."""
    out = json.loads(json.dumps(settings))
    hooks = out.get('hooks', {})
    for event in list(hooks):
        groups = []
        for g in hooks[event]:
            kept = [h for h in g.get('hooks', []) if not any(m in h.get('command', '') for m in MANAGED_HOOK_MARKS)]
            if kept:
                groups.append({**g, 'hooks': kept})
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if install:
        for event, groups in PREVIEW_HOOKS.items():
            hooks.setdefault(event, []).extend(json.loads(json.dumps(groups)))
    if hooks:
        out['hooks'] = hooks
    else:
        out.pop('hooks', None)
    return out


def digest(path: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in path.rglob('*') if x.is_file()):
        h.update(p.relative_to(path).as_posix().encode() + b'\0')
        h.update(p.read_bytes())
    return h.hexdigest()


def merge_bridge(text: str) -> str:
    if START in text or END in text:
        if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
            raise ValueError('malformed managed instruction block')
        before, rest = text.split(START, 1)
        _, after = rest.split(END, 1)
        return before + BRIDGE + after
    return text.rstrip() + ('\n\n' if text.strip() else '') + BRIDGE + '\n'


def backup(root: Path, path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_symlink():
        target = root / '.agent-runtime/workflow-backups/symlinks' / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_symlink():
            target.symlink_to(path.readlink())
        return
    key = digest(path) if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    target = root / '.agent-runtime/workflow-backups' / key / path.relative_to(root)
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        shutil.copytree(path, target)
    else:
        shutil.copy2(path, target)


def sync(root: Path, check: bool) -> dict:
    root = root.resolve()
    if not (root / 'AGENTS.md').is_file():
        raise ValueError('local AGENTS.md is required before shared installation')
    if (root / '.agent/shared').resolve() != CORE:
        raise ValueError('run the script from this repository\'s pinned .agent/shared')
    manifest = json.loads((root / 'agent-profile.json').read_text())
    shared = sorted((CORE / 'skills').glob('*/SKILL.md'))
    local = sorted((root / 'agent_local/skills').glob('*/SKILL.md'))
    sources = {p.parent.name: p.parent for p in shared}
    for p in local:
        if p.parent.name in sources:
            raise ValueError(f'local skill shadows shared skill: {p.parent.name}')
        sources[p.parent.name] = p.parent
    targets = set()
    for entry in manifest.get('harnesses', {}).values():
        rel = Path(entry['skills_dir'])
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('harness paths must stay within the repository')
        target = root / rel
        if not target.resolve().is_relative_to(root):
            raise ValueError('harness target escapes repository')
        targets.add(target)
    if not targets:
        raise ValueError('no harnesses declared')
    mismatches = []
    # Preflight every instruction before changing any managed file.
    bridges = {}
    for rel in BRIDGES:
        path = root / rel
        if path.is_symlink():
            raise ValueError(f'instruction bridge is a symlink: {rel}')
        old = path.read_text() if path.exists() else ''
        bridges[path] = merge_bridge(old)
    settings_path = root / '.claude/settings.json'
    if settings_path.is_symlink():
        raise ValueError('.claude/settings.json is a symlink')
    try:
        old_settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    except ValueError as exc:
        raise ValueError(f'.claude/settings.json is not valid JSON: {exc}') from exc
    new_settings = merge_hooks(old_settings, (root / 'site/site.json').is_file())
    for target in sorted(targets):
        for name, source in sources.items():
            dest = target / name
            if dest.is_dir() and digest(dest) == digest(source):
                continue
            mismatches.append(str(dest.relative_to(root)))
            if not check:
                backup(root, dest)
                if dest.is_symlink():
                    dest.unlink()
                elif dest.exists():
                    if dest.is_dir():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, dest)
    for path, content in bridges.items():
        if path.exists() and path.read_text() == content:
            continue
        mismatches.append(str(path.relative_to(root)))
        if not check:
            backup(root, path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
    if new_settings != old_settings and (settings_path.exists() or new_settings):
        mismatches.append(str(settings_path.relative_to(root)))
        if not check:
            backup(root, settings_path)
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(json.dumps(new_settings, indent=2) + '\n')
    return {'shared_skills': len(shared), 'local_skills': len(local),
            'targets': [str(x.relative_to(root)) for x in sorted(targets)],
            'mismatches' if check else 'updated': mismatches}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    try:
        result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], check=True,
                                capture_output=True, text=True)
        report = sync(Path(result.stdout.strip()), args.check)
        print(json.dumps(report, indent=2))
        return int(bool(report.get('mismatches')))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'workflow-sync: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
