#!/usr/bin/env python3
"""Index explicit local session stores without exporting transcript text.

JSON/JSONL adapters accept common role/content, message, session_meta/payload,
cwd, timestamp and session-id fields. Unsupported/broken inputs remain reported.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys


def stamp(value):
    if isinstance(value,(int,float)):
        return datetime.fromtimestamp(value/(1000 if value>10**11 else 1),timezone.utc)
    if isinstance(value,str):
        try:
            d=datetime.fromisoformat(value.replace('Z','+00:00'))
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:return None
    return None


def objects(value):
    if isinstance(value,dict):
        yield value
        for key in ('payload','message','messages','data','session','metadata'):
            yield from objects(value.get(key))
    elif isinstance(value,list):
        for item in value:yield from objects(item)


def inspect_file(path, repo, since, until):
    raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    text=raw.decode('utf-8')
    values=[json.loads(line) for line in text.splitlines() if line.strip()] if path.suffix=='.jsonl' else [json.loads(text)]
    nodes=[n for v in values for n in objects(v)]
    roots={str(n[k]) for n in nodes for k in ('cwd','working_directory','repository_path','repo_path') if isinstance(n.get(k),str)}
    matches=any(Path(s).resolve()==repo or Path(s).resolve().is_relative_to(repo) for s in roots)
    if not matches:return None
    times=[t for n in nodes for k in ('timestamp','created_at','createdAt','updated_at','time') if (t:=stamp(n.get(k)))]
    if times and (max(times)<since or min(times)>until):return None
    messages=[]
    for n in nodes:
        if n.get('role') in {'user','assistant'} and 'content' in n:
            # Do not export private text or hidden reasoning: hashes only.
            content=n['content']
            if isinstance(content,list):content=[x for x in content if isinstance(x,dict) and x.get('type') in {'text','input_text','output_text'}]
            if content:messages.append({'role':n['role'],'content':content})
    digest=hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest() if messages else sha
    return {'file':str(path),'sha256':sha,'message_digest':digest,'visible_messages':len(messages),
            'first_timestamp':min(times).isoformat() if times else None,'last_timestamp':max(times).isoformat() if times else None,
            'coverage':'matched-repository-and-window' if times else 'matched-repository-time-unknown'}


def collect(repo, sources, since, until):
    entries=[];limitations=[];seen={}
    for label,root in sources:
        if not root.exists():limitations.append({'source':label,'reason':'unavailable'});continue
        paths=[root] if root.is_file() else sorted(p for p in root.rglob('*') if p.is_file() and p.suffix in {'.json','.jsonl'})
        for path in paths:
            try:
                item=inspect_file(path,repo,since,until)
                if item:
                    item['source']=label;key=item['message_digest']
                    if key in seen:seen[key].setdefault('mirrors',[]).append(str(path))
                    else:seen[key]=item;entries.append(item)
            except (OSError,ValueError,UnicodeError) as e:
                limitations.append({'source':label,'file':str(path),'reason':type(e).__name__})
    return {'schema_version':1,'repository':str(repo),'since':since.isoformat(),'until':until.isoformat(),'sessions':entries,'limitations':limitations,
            'coverage_note':'Only explicitly supplied accessible stores were scanned. Unnamed machines/harnesses are not covered. This index contains no reasoning narrative.'}


# ---------------------------------------------------------------------------
# Harness adapters (metadata only).
#
# Each adapter yields dicts with: tool, session (sanitized id), models (list of
# model ids), cwd, first/last (aware datetimes or None), store. Adapters read
# only working directory, timestamps, model/provider ids and session ids; they
# never return message text.
# ---------------------------------------------------------------------------
import os
import re
import sqlite3
import subprocess

HOME = Path(os.path.expanduser('~'))


def sanitize(session_id):
    """Short, non-secret session handle (enough to correlate, not to replay)."""
    value = re.sub(r'^(ses_|rollout-[0-9T:-]+-)', '', str(session_id))
    return value[:8] if value else '?'


def _jsonl(path):
    with open(path, encoding='utf-8', errors='ignore') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _span(times):
    times = [t for t in times if t]
    return (min(times), max(times)) if times else (None, None)


def adapt_claude(root):
    """Claude Code CLI: ~/.claude/projects/<slug>/<uuid>.jsonl (+ subagents)."""
    for path in sorted(Path(root).glob('*/**/*.jsonl')):
        cwd = None; models = set(); times = []; sid = None
        for record in _jsonl(path):
            cwd = cwd or record.get('cwd')
            sid = sid or record.get('sessionId')
            times.append(stamp(record.get('timestamp')))
            message = record.get('message')
            if isinstance(message, dict) and isinstance(message.get('model'), str):
                if not message['model'].startswith('<'):
                    models.add(message['model'])
        first, last = _span(times)
        yield {'tool': 'claude-code', 'session': sanitize(sid or path.stem), 'models': sorted(models),
               'cwd': cwd, 'first': first, 'last': last, 'store': str(path)}


def adapt_codex(root):
    """Codex CLI rollouts: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl."""
    for path in sorted(Path(root).rglob('*.jsonl')):
        cwd = None; models = set(); times = []; sid = None
        for record in _jsonl(path):
            payload = record.get('payload') if isinstance(record.get('payload'), dict) else {}
            times.append(stamp(record.get('timestamp')))
            if record.get('type') == 'session_meta':
                cwd = payload.get('cwd') or cwd
                sid = payload.get('id') or payload.get('session_id') or sid
            elif record.get('type') == 'turn_context':
                cwd = cwd or payload.get('cwd')
                if isinstance(payload.get('model'), str):
                    models.add(payload['model'])
        first, last = _span(times)
        yield {'tool': 'codex', 'session': sanitize(sid or path.stem), 'models': sorted(models),
               'cwd': cwd, 'first': first, 'last': last, 'store': str(path)}


def adapt_opencode(root):
    """OpenCode: opencode.db (read-only) and legacy storage/session/**.json."""
    root = Path(root)
    database = root / 'opencode.db' if root.is_dir() else root
    if database.is_file() and database.suffix == '.db':
        connection = sqlite3.connect(f'file:{database}?mode=ro', uri=True)
        try:
            rows = connection.execute('select id, directory, time_created, time_updated from session').fetchall()
            for sid, directory, created, updated in rows:
                models = {f'{p}/{m}' if p else m for p, m in connection.execute(
                    "select json_extract(data,'$.providerID'), json_extract(data,'$.modelID') from message "
                    "where session_id=? and json_extract(data,'$.role')='assistant'", (sid,)) if m}
                yield {'tool': 'opencode', 'session': sanitize(sid), 'models': sorted(models), 'cwd': directory,
                       'first': stamp(created), 'last': stamp(updated), 'store': str(database)}
        finally:
            connection.close()
    storage = root / 'storage' / 'session' if root.is_dir() else None
    if storage and storage.is_dir():
        for path in sorted(storage.rglob('*.json')):
            try:
                info = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if not isinstance(info, dict) or 'directory' not in info:
                continue
            time = info.get('time') or {}
            yield {'tool': 'opencode', 'session': sanitize(info.get('id', path.stem)), 'models': [],
                   'cwd': info.get('directory'), 'first': stamp(time.get('created')),
                   'last': stamp(time.get('updated')), 'store': str(path)}


def adapt_opencode_api(directory):
    """OpenCode server API (tools/opencode_api.py); session list only."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import opencode_api  # noqa: E402  (credentials stay inside the client)
    for info in opencode_api.Client().sessions(directory):
        time = info.get('time') or {}
        yield {'tool': 'opencode', 'session': sanitize(info.get('id')), 'models': [],
               'cwd': info.get('directory'), 'first': stamp(time.get('created')),
               'last': stamp(time.get('updated')), 'store': 'opencode-api'}


def adapt_openclaw(root):
    """OpenClaw: `openclaw sessions --all-agents --json` output or legacy JSONL.

    `root` is either a JSON file holding that output, the literal `cli`
    (invoke the CLI), or an agents directory with legacy */sessions/*.jsonl.
    """
    if str(root) == 'cli':
        output = subprocess.run(['openclaw', 'sessions', '--all-agents', '--json', '--limit', 'all'],
                                check=True, capture_output=True, text=True).stdout
        data = json.loads(output)
    elif Path(root).is_file():
        data = json.loads(Path(root).read_text(encoding='utf-8'))
    else:
        data = None
    if data is not None:
        for item in data.get('sessions', []):
            provider = item.get('modelProvider'); model = item.get('model')
            models = [f'{provider}/{model}' if provider and model and '/' not in model else model] if model else []
            yield {'tool': 'openclaw', 'session': sanitize(item.get('sessionId', '')), 'models': models,
                   'cwd': item.get('spawnedCwd') or item.get('spawnedWorkspaceDir'),
                   'first': stamp(item.get('sessionStartedAt') or item.get('updatedAt')),
                   'last': stamp(item.get('updatedAt')), 'store': 'openclaw-sessions'}
        return
    for path in sorted(Path(root).glob('*/sessions/*.jsonl')):
        cwd = None; models = set(); times = []; sid = None
        for record in _jsonl(path):
            if record.get('type') == 'session':
                sid = record.get('id') or sid; cwd = record.get('cwd') or cwd
            if record.get('type') == 'model_change' and record.get('modelId'):
                provider = record.get('provider')
                models.add(f"{provider}/{record['modelId']}" if provider else record['modelId'])
            times.append(stamp(record.get('timestamp')))
        first, last = _span(times)
        yield {'tool': 'openclaw', 'session': sanitize(sid or path.stem), 'models': sorted(models),
               'cwd': cwd, 'first': first, 'last': last, 'store': str(path)}


ADAPTERS = {'claude-code': adapt_claude, 'codex': adapt_codex, 'opencode': adapt_opencode,
            'opencode-api': adapt_opencode_api, 'openclaw': adapt_openclaw}
DEFAULT_STORES = [('claude-code', HOME / '.claude' / 'projects'), ('codex', HOME / '.codex' / 'sessions'),
                  ('opencode', HOME / '.local' / 'share' / 'opencode'), ('openclaw', 'cli')]


def repo_roots(repo, aliases):
    """The repository, its worktrees, and aliased historical paths."""
    roots = {str(Path(repo).resolve())}
    try:
        listing = subprocess.run(['git', '-C', str(repo), 'worktree', 'list', '--porcelain'],
                                 capture_output=True, text=True, check=False).stdout
        roots |= {line[9:] for line in listing.splitlines() if line.startswith('worktree ')}
    except OSError:
        pass
    roots |= {str(a) for a in aliases}
    return sorted(r.rstrip('/') for r in roots if r)


def cwd_matches(cwd, roots):
    if not cwd:
        return False
    cwd = str(cwd).rstrip('/')
    return any(cwd == r or cwd.startswith(r + '/') for r in roots)


def index(roots, stores, since, until):
    sessions = []; limitations = []
    for kind, location in stores:
        if location != 'cli' and kind != 'opencode-api' and not Path(location).exists():
            limitations.append({'source': kind, 'reason': 'unavailable'}); continue
        try:
            for item in ADAPTERS[kind](location):
                if not cwd_matches(item['cwd'], roots):
                    continue
                if item['first'] and item['last'] and (item['last'] < since or item['first'] > until):
                    continue
                sessions.append(item)
        except Exception as error:  # report, never abort the whole index
            limitations.append({'source': kind, 'reason': type(error).__name__})
    unique = {}
    for item in sessions:  # migrated copies share tool + session id
        key = (item['tool'], item['session'])
        if key in unique:
            kept = unique[key]
            kept['models'] = sorted(set(kept['models']) | set(item['models']))
            kept['first'] = min(filter(None, [kept['first'], item['first']]), default=None)
            kept['last'] = max(filter(None, [kept['last'], item['last']]), default=None)
        else:
            unique[key] = dict(item)
    out = []
    for item in sorted(unique.values(), key=lambda x: (x['first'] or since, x['tool'], x['session'])):
        item.pop('store', None)
        item['first'] = item['first'].isoformat() if item['first'] else None
        item['last'] = item['last'].isoformat() if item['last'] else None
        out.append(item)
    return {'schema_version': 2, 'roots': roots, 'since': since.isoformat(), 'until': until.isoformat(),
            'sessions': out, 'limitations': limitations,
            'coverage_note': 'Metadata only (cwd, timestamps, model and session ids). No transcript text.'}


# Harness-internal helpers that do not author content (e.g. Codex approval review).
INTERNAL_MODELS = {'codex-auto-review'}

HARNESS_NAMES = {'claude-code': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'openclaw': 'OpenClaw'}


def commit_fields(report, host=None):
    """`AI model(s):` and `AI session(s):` lines for the process-log message."""
    # The same model is recorded as 'anthropic/claude-opus-5-5' by some harnesses and as
    # 'claude-opus-5-5' by others; list each model once, without the provider prefix.
    models = sorted({m.split('/', 1)[-1] for s in report['sessions'] for m in s['models']
                     if m and m not in INTERNAL_MODELS and m.split('/', 1)[-1] not in INTERNAL_MODELS})
    where = f'@{host}' if host else ''
    sessions = [f"{HARNESS_NAMES.get(s['tool'], s['tool'])} {s['session']}{where}" for s in report['sessions']]
    return (f"AI model(s): {', '.join(models) if models else '(ledger found none; fill in by hand)'}\n"
            f"AI session(s): {', '.join(sessions) if sessions else '(ledger found none; fill in by hand)'}")


def last_commit_time(repo):
    value = subprocess.run(['git', '-C', str(repo), 'log', '-1', '--format=%cI'],
                           capture_output=True, text=True, check=False).stdout.strip()
    return stamp(value) if value else datetime(1970, 1, 1, tzinfo=timezone.utc)


def remote(host, argv):
    """Run this indexer on HOST over SSH (script on stdin); returns its JSON."""
    script = Path(__file__).read_bytes()
    command = ['ssh', '-o', 'BatchMode=yes', host, 'python3', '-I', '-', *[_quote(a) for a in argv]]
    done = subprocess.run(command, input=script, capture_output=True, check=False, timeout=600)
    if done.returncode:
        raise RuntimeError(f'remote {host} failed ({done.returncode})')
    return json.loads(done.stdout)


def _quote(value):
    import shlex
    return shlex.quote(value)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo', type=Path, required=True)
    p.add_argument('--since', help='ISO time; default: last commit (with --since-last-commit)')
    p.add_argument('--until', help='ISO time; default: now')
    p.add_argument('--since-last-commit', action='store_true')
    p.add_argument('--source', action='append', default=[], help='legacy harness=path JSON/JSONL scan')
    p.add_argument('--store', action='append', default=[],
                   help=f"adapter=path ({', '.join(ADAPTERS)}); openclaw=cli calls the CLI")
    p.add_argument('--auto', action='store_true', help='scan the default stores of this machine')
    p.add_argument('--alias', action='append', default=[], help='historical/moved repository path')
    p.add_argument('--remote', action='append', default=[], help='SSH host to index too (metadata only)')
    p.add_argument('--format', choices=['json', 'fields'], default='json')
    a = p.parse_args(argv)
    until = stamp(a.until) if a.until else datetime.now(timezone.utc)
    since = stamp(a.since) if a.since else (last_commit_time(a.repo) if a.since_last_commit else None)
    if not since or not until or since > until:
        p.error('valid ordered ISO timestamps required (--since or --since-last-commit)')
    if a.source and not (a.store or a.auto):
        sources = []
        for s in a.source:
            label, sep, path = s.partition('=')
            if not sep or not label or not path:
                p.error('source must be harness=path')
            sources.append((label, Path(path)))
        print(json.dumps(collect(a.repo.resolve(), sources, since, until), indent=2)); return 0
    stores = list(DEFAULT_STORES) if a.auto else []
    for s in a.store:
        kind, sep, path = s.partition('=')
        if kind not in ADAPTERS or not sep:
            p.error(f'store must be one of {sorted(ADAPTERS)}=path')
        stores.append((kind, path if path == 'cli' or kind == 'opencode-api' else Path(path).expanduser()))
    roots = repo_roots(a.repo, a.alias) if a.repo.exists() else sorted({str(a.repo), *a.alias})
    report = index(roots, stores, since, until)
    report['host'] = os.uname().nodename
    for host in a.remote:
        remote_args = ['--repo', str(a.repo), '--since', since.isoformat(), '--until', until.isoformat(), '--auto']
        for alias in a.alias:
            remote_args += ['--alias', alias]
        try:
            other = remote(host, remote_args)
            for item in other['sessions']:
                item['host'] = host
            report['sessions'] += other['sessions']; report['limitations'] += other['limitations']
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            report['limitations'].append({'source': f'remote:{host}', 'reason': str(error)})
    if a.format == 'fields':
        print(commit_fields(report))
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
