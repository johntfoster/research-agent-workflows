#!/usr/bin/env python3
"""Install/check the pinned shared workflow for OpenCode without copying skills.

OpenCode (2.x) is the only supported agent interface. A paper's ``opencode.json``
lists ``.agent/shared/skills`` and ``agent_local/skills`` under ``skills``, so
OpenCode loads both catalogs in place; AGENTS.md keeps a short managed block
that any reader (person or agent) can follow.

    python3 .agent/shared/tools/sync_agent_workflows.py                  # write AGENTS.md block + opencode.json
    python3 .agent/shared/tools/sync_agent_workflows.py --check          # audit only (exit 1 on drift)
    python3 .agent/shared/tools/sync_agent_workflows.py --prune-legacy   # also remove generated legacy bridges

Legacy bridges from releases before 0.12 (CLAUDE.md, GEMINI.md,
.github/copilot-instructions.md, the preview hooks in .claude/settings.json and
the skill copies in .claude/, .agents/, .codex/, .github/skills, .opencode/skills)
are reported. OpenCode itself also loads .claude/skills, .agents/skills and
.opencode/skills, so a stale copy there would be a second skill with the same
name. ``--prune-legacy`` removes only what this tool generated: symlinks, and
copies whose files equal a version of that skill in the shared (or local)
history. Anything else is kept and reported as manual.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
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
project-specific skills remain in `agent_local/skills/`. OpenCode loads both in
place through `opencode.json`; no copies are made.
Route substantive work with `python3 .agent/shared/tools/agentctl route "<task>"`.
Use the four conditional collaboration checkpoints in `AGENTS.shared.md` when
resuming, applying author corrections, diagnosing numerics or repeating reviews.
After cloning and initializing the pinned submodule, run
`python3 .agent/shared/tools/sync_agent_workflows.py`; use `--check` to audit.
Installation does not authorize manuscript edits, simulations or publication.
{END}'''
CONFIG = 'opencode.json'
SCHEMA = 'https://opencode.ai/config.json'
SKILL_PATHS = ['.agent/shared/skills', 'agent_local/skills']
INSTRUCTIONS = ['.agent/shared/AGENTS.shared.md']
# Desktop GUI plugins run only on the machine of OpenCode Desktop, so they are installed there
# (tools/install_desktop_plugins.py), never listed in a paper's opencode.json; drop old entries.
RETIRED_PLUGINS = ['./.agent/shared/opencode-plugins/tex-source-open']
OTHER_CONFIGS = ('opencode.jsonc', '.opencode/opencode.json', '.opencode/opencode.jsonc')
LEGACY_BRIDGES = ('CLAUDE.md', 'GEMINI.md', '.github/copilot-instructions.md')
LEGACY_SKILL_DIRS = ('.claude/skills', '.agents/skills', '.codex/skills', '.github/skills', '.opencode/skills')
AUTOLOADED = ('.claude/skills', '.agents/skills', '.opencode/skills')   # read by OpenCode 2.6.5 itself
LEGACY_SETTINGS = '.claude/settings.json'
MANAGED_HOOK_MARKS = ('tools/preprint_site/ask_', 'preview_ask_router.py')
LEGACY_HARNESSES = {'claude', 'codex', 'copilot', 'codex-legacy', 'gemini'}


# ------------------------------------------------------------------ helpers
def blob_id(data: bytes) -> str:
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def tree_files(path: Path) -> frozenset:
    return frozenset((p.relative_to(path).as_posix(), blob_id(p.read_bytes()))
                     for p in path.rglob('*') if p.is_file() and not p.is_symlink())


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ''


def history(repo: Path, base: str) -> dict[str, set[frozenset]]:
    """Every committed version of each skill folder under `base`: name -> {file sets}."""
    out: dict[str, set[frozenset]] = {}
    top = git(repo, 'rev-parse', '--show-toplevel').strip()
    if not top or Path(top).resolve() != repo.resolve():
        return out          # not its own checkout (for example a plain copy): no history to match
    for commit in git(repo, 'log', '--format=%H', '--', base).split():
        files: dict[str, set] = {}
        for line in git(repo, 'ls-tree', '-r', commit, '--', base + '/').splitlines():
            meta, _, path = line.partition('\t')
            parts = meta.split()
            if len(parts) != 3 or parts[1] != 'blob' or parts[0] == '120000':
                continue
            rel = path[len(base) + 1:]
            name, _, inner = rel.partition('/')
            if inner:
                files.setdefault(name, set()).add((inner, parts[2]))
        for name, fs in files.items():
            out.setdefault(name, set()).add(frozenset(fs))
    return out


def skill_name(skill_md: Path) -> str:
    text = skill_md.read_text(encoding='utf-8', errors='replace')
    if text.startswith('---\n'):
        end = text.find('\n---', 4)
        m = re.search(r'^name:\s*["\']?([^"\'\n]+?)["\']?\s*$', text[4:end if end > 0 else 0], re.M)
        if m:
            return m.group(1).strip()
    return skill_md.parent.name


def catalog(base: Path) -> dict[str, Path]:
    return {skill_name(p): p.parent for p in sorted(base.glob('*/SKILL.md'))} if base.is_dir() else {}


def merge_bridge(text: str) -> str:
    if START in text or END in text:
        if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
            raise ValueError('malformed managed instruction block')
        before, rest = text.split(START, 1)
        _, after = rest.split(END, 1)
        return before + BRIDGE + after
    return text.rstrip() + ('\n\n' if text.strip() else '') + BRIDGE + '\n'


def strip_bridge(text: str) -> str:
    if START in text and END in text and text.index(START) < text.index(END):
        before, rest = text.split(START, 1)
        return before + rest.split(END, 1)[1]
    return text


def merge_config(config: dict) -> dict:
    """opencode.json with the shared skill paths and instructions first; other keys kept."""
    out = json.loads(json.dumps(config))
    out.setdefault('$schema', SCHEMA)
    for key, wanted in (('skills', SKILL_PATHS), ('instructions', INSTRUCTIONS)):
        have = out.get(key, [])
        if not isinstance(have, list):
            raise ValueError(f'{CONFIG}: "{key}" must be a list')
        out[key] = wanted + [x for x in have if x not in wanted]
    if isinstance(out.get('plugins'), list):
        out['plugins'] = [x for x in out['plugins'] if x not in RETIRED_PLUGINS]
        if not out['plugins']:
            del out['plugins']
    return out


def strip_hooks(settings: dict) -> dict:
    """settings without the preview hooks that releases before 0.12 installed."""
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
    if hooks:
        out['hooks'] = hooks
    else:
        out.pop('hooks', None)
    return out


def backup(root: Path, path: Path) -> None:
    target = root / '.agent-runtime/workflow-backups/pre-0.12' / path.relative_to(root)
    if target.exists() or target.is_symlink():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        target.symlink_to(path.readlink())
    elif path.is_dir():
        shutil.copytree(path, target, symlinks=True)
    else:
        shutil.copy2(path, target)


def remove(root: Path, path: Path) -> None:
    backup(root, path)
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


# ------------------------------------------------------------------ legacy scan
def legacy_items(root: Path, shared: dict[str, Path], local: dict[str, Path]) -> list[dict]:
    """Legacy bridge files and skill copies: {path, kind: generated|manual, ...}."""
    items: list[dict] = []
    for rel in LEGACY_BRIDGES:
        p = root / rel
        if p.is_symlink() or p.is_file():
            rest = '' if p.is_symlink() else strip_bridge(p.read_text(errors='replace'))
            generated = p.is_symlink() or (START in p.read_text(errors='replace') and not rest.strip())
            items.append({'path': rel, 'kind': 'generated' if generated else 'manual'})
    settings = root / LEGACY_SETTINGS
    if settings.is_file() and not settings.is_symlink():
        try:
            data = json.loads(settings.read_text())
        except ValueError:
            data = None
        if isinstance(data, dict) and strip_hooks(data) != data:
            items.append({'path': LEGACY_SETTINGS, 'kind': 'generated', 'part': 'preview hooks'})
    dirs = [d for d in LEGACY_SKILL_DIRS if (root / d).is_dir() or (root / d).is_symlink()]
    if not dirs:
        return items
    known = history(CORE, 'skills')
    for name, fs in history(root, 'agent_local/skills').items():
        known.setdefault(name, set()).update(fs)
    for name, src in {**shared, **local}.items():
        known.setdefault(src.name, set()).add(tree_files(src))
    for d in dirs:
        base = root / d
        if base.is_symlink():
            items.append({'path': d, 'kind': 'generated', 'autoloaded': d in AUTOLOADED})
            continue
        for entry in sorted(base.iterdir()):
            rel = entry.relative_to(root).as_posix()
            if entry.is_symlink():
                kind = 'generated'
            elif entry.is_dir():
                kind = 'generated' if tree_files(entry) in known.get(entry.name, set()) else 'manual'
            else:
                kind = 'manual'
            items.append({'path': rel, 'kind': kind, 'autoloaded': d in AUTOLOADED})
    return items


def prune(root: Path, items: list[dict]) -> list[str]:
    removed = []
    for item in items:
        if item['kind'] != 'generated':
            continue
        p = root / item['path']
        if item['path'] == LEGACY_SETTINGS:
            data = strip_hooks(json.loads(p.read_text()))
            backup(root, p)
            if data:
                p.write_text(json.dumps(data, indent=2) + '\n')
            else:
                p.unlink()
        elif p.exists() or p.is_symlink():
            remove(root, p)
        removed.append(item['path'])
    for d in (*LEGACY_SKILL_DIRS, '.claude', '.agents', '.codex', '.opencode'):
        p = root / d
        if p.is_dir() and not p.is_symlink() and not any(p.iterdir()):
            p.rmdir()
    return removed


# ------------------------------------------------------------------ sync
def harness_notes(manifest: dict) -> list[str]:
    harnesses = manifest.get('harnesses', {})
    if not isinstance(harnesses, dict):
        raise ValueError('"harnesses" must be an object')
    legacy = sorted(set(harnesses) - {'opencode'})
    unknown = [h for h in legacy if h not in LEGACY_HARNESSES]
    if unknown:
        raise ValueError(f'unsupported harness(es): {", ".join(unknown)}; only "opencode" is supported')
    return [f'harness "{h}" is deprecated and ignored (OpenCode only since 0.12.0); '
            'remove it from agent-profile.json' for h in legacy]


def sync(root: Path, check: bool, prune_legacy: bool = False) -> dict:
    root = root.resolve()
    if not (root / 'AGENTS.md').is_file():
        raise ValueError('local AGENTS.md is required before shared installation')
    if (root / '.agent/shared').resolve() != CORE:
        raise ValueError('run the script from this repository\'s pinned .agent/shared')
    manifest = json.loads((root / 'agent-profile.json').read_text())
    notes = harness_notes(manifest)
    shared = catalog(CORE / 'skills')
    local = catalog(root / 'agent_local/skills')
    clash = sorted(set(shared) & set(local))
    if clash:
        # OpenCode registers both copies under one name; agentctl's rule forbids it.
        raise ValueError(f'local skill shadows shared skill: {", ".join(clash)}; rename the local skill')
    agents = root / 'AGENTS.md'
    if agents.is_symlink():
        raise ValueError('AGENTS.md is a symlink')
    config_path = root / CONFIG
    if config_path.is_symlink():
        raise ValueError(f'{CONFIG} is a symlink')
    try:
        old_config = json.loads(config_path.read_text()) if config_path.exists() else {}
    except ValueError as exc:
        raise ValueError(f'{CONFIG} is not plain JSON ({exc}); move comments out or merge it by hand') from exc
    if not isinstance(old_config, dict):
        raise ValueError(f'{CONFIG} must be a JSON object')
    new_config = merge_config(old_config)
    for other in OTHER_CONFIGS:
        if (root / other).exists():
            notes.append(f'{other} also configures OpenCode for this project; keep skills in {CONFIG}')
    changes = []
    old_agents = agents.read_text()
    new_agents = merge_bridge(old_agents)
    if new_agents != old_agents:
        changes.append('AGENTS.md')
        if not check:
            agents.write_text(new_agents)
    if new_config != old_config:
        changes.append(CONFIG)
        if not check:
            config_path.write_text(json.dumps(new_config, indent=2) + '\n')
    legacy = legacy_items(root, shared, local)
    removed = prune(root, legacy) if prune_legacy and not check else []
    remaining = [i for i in legacy if i['path'] not in removed]
    report = {'shared_skills': len(shared), 'local_skills': len(local), 'config': CONFIG,
              'skill_paths': SKILL_PATHS, ('mismatches' if check else 'updated'): changes,
              'legacy': remaining, 'notes': notes}
    if removed:
        report['pruned'] = removed
    return report


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='audit only; exit 1 on drift or legacy bridges')
    mode.add_argument('--prune-legacy', action='store_true',
                      help='also remove generated legacy bridges (backups in .agent-runtime/workflow-backups)')
    args = p.parse_args()
    try:
        result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], check=True,
                                capture_output=True, text=True)
        report = sync(Path(result.stdout.strip()), args.check, args.prune_legacy)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'workflow-sync: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    if report['legacy'] and not args.check:
        print('workflow-sync: legacy bridges remain; run with --prune-legacy to remove the generated ones',
              file=sys.stderr)
    if args.check:
        return int(bool(report['mismatches'] or report['legacy']))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
