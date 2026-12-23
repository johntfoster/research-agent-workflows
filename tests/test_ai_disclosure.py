"""Session-ledger adapters, history-derived AI disclosure, and the hook.

All stores are synthetic fixtures; no real transcripts are read.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / 'tools'))
import ai_disclosure  # noqa: E402
import session_ledger as sl  # noqa: E402

SINCE = datetime(2026, 1, 1, tzinfo=timezone.utc)
UNTIL = datetime(2027, 1, 1, tzinfo=timezone.utc)
SECRET = 'PRIVATE-TRANSCRIPT-TEXT'


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))


class LedgerAdapters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.base = Path(self.tmp.name)
        self.repo = '/work/paper'; self.old = '/old/home/paper'

    def tearDown(self):
        self.tmp.cleanup()

    def run_index(self, kind, location, roots=None):
        report = sl.index(roots or [self.repo, self.old], [(kind, location)], SINCE, UNTIL)
        self.assertNotIn(SECRET, json.dumps(report))
        return report

    def test_claude_code(self):
        root = self.base / 'claude'
        jsonl(root / '-work-paper' / 'aaaaaaaa-1111.jsonl', [
            {'cwd': self.repo + '/paper', 'sessionId': 'aaaaaaaa-1111', 'timestamp': '2026-12-14T10:00:00Z',
             'message': {'role': 'assistant', 'model': 'claude-opus-5-5', 'content': SECRET}},
            {'cwd': self.repo, 'timestamp': '2026-12-15T10:00:00Z', 'message': {'model': '<synthetic>'}}])
        jsonl(root / '-elsewhere' / 'bbbbbbbb.jsonl', [{'cwd': '/work/other', 'timestamp': '2026-12-14T10:00:00Z'}])
        # migrated copy of the same session under the old path slug
        jsonl(root / '-old-home-paper' / 'aaaaaaaa-1111.jsonl', [
            {'cwd': self.old, 'sessionId': 'aaaaaaaa-1111', 'timestamp': '2026-12-13T10:00:00Z',
             'message': {'model': 'claude-opus-5-5'}}])
        report = self.run_index('claude-code', root)
        self.assertEqual([(s['tool'], s['session'], s['models']) for s in report['sessions']],
                         [('claude-code', 'aaaaaaaa', ['claude-opus-5-5'])])
        self.assertTrue(report['sessions'][0]['first'].startswith('2026-12-13'))

    def test_codex(self):
        root = self.base / 'codex'
        jsonl(root / '2026/09/19/rollout-2026-09-19T10-00-00-0199aaaa-bbbb.jsonl', [
            {'type': 'session_meta', 'timestamp': '2026-09-19T10:00:00Z', 'payload': {'id': '0199aaaa-bbbb', 'cwd': self.old}},
            {'type': 'turn_context', 'timestamp': '2026-09-19T10:01:00Z', 'payload': {'model': 'gpt-6-astra', 'cwd': self.old}},
            {'type': 'turn_context', 'timestamp': '2026-09-19T10:02:00Z', 'payload': {'model': 'codex-auto-review'}},
            {'type': 'response_item', 'timestamp': '2026-09-19T10:03:00Z', 'payload': {'content': SECRET}}])
        report = self.run_index('codex', root)
        self.assertEqual(report['sessions'][0]['models'], ['codex-auto-review', 'gpt-6-astra'])
        self.assertEqual(sl.commit_fields(report).splitlines()[0], 'AI model(s): gpt-6-astra')
        self.assertEqual(self.run_index('codex', root, roots=[self.repo])['sessions'], [])

    def test_commit_fields_lists_each_model_once(self):
        report = {'sessions': [
            {'tool': 'openclaw', 'session': '12864db1', 'models': ['anthropic/claude-opus-5-5']},
            {'tool': 'claude-code', 'session': '0e246cb9', 'models': ['claude-opus-5-5', 'codex-auto-review']}]}
        self.assertEqual(sl.commit_fields(report).splitlines()[0], 'AI model(s): claude-opus-5-5')

    def test_opencode_database_and_legacy_storage(self):
        root = self.base / 'opencode'; root.mkdir()
        db = sqlite3.connect(root / 'opencode.db')
        db.execute('create table session (id text, directory text, time_created int, time_updated int)')
        db.execute('create table message (id text, session_id text, data text)')
        db.execute("insert into session values ('ses_abcdef123', ?, 1797000000000, 1797000100000)", (self.repo,))
        db.execute("insert into session values ('ses_zzz', '/elsewhere', 1797000000000, 1797000100000)")
        db.execute("insert into message values ('m1','ses_abcdef123',?)",
                   (json.dumps({'role': 'assistant', 'providerID': 'deepseek', 'modelID': 'deepseek-v4-pro', 'text': SECRET}),))
        db.commit(); db.close()
        legacy = root / 'storage' / 'session' / 'proj'; legacy.mkdir(parents=True)
        (legacy / 'ses_legacy01.json').write_text(json.dumps(
            {'id': 'ses_legacy01', 'directory': self.old, 'title': SECRET, 'time': {'created': 1790000000000, 'updated': 1790000001000}}))
        report = self.run_index('opencode', root)
        self.assertEqual({(s['session'], tuple(s['models'])) for s in report['sessions']},
                         {('abcdef12', ('deepseek/deepseek-v4-pro',)), ('legacy01', ())})

    def test_openclaw_cli_json_and_legacy_jsonl(self):
        listing = self.base / 'openclaw.json'
        listing.write_text(json.dumps({'sessions': [
            {'sessionId': '449e611e-ceda', 'model': 'claude-opus-5-5', 'modelProvider': 'anthropic',
             'spawnedCwd': self.repo, 'sessionStartedAt': 1797862000000, 'updatedAt': 1797863000000, 'label': SECRET},
            {'sessionId': 'no-cwd', 'model': 'gpt-6.1-sol', 'modelProvider': 'openai', 'updatedAt': 1797863000000}]}))
        report = self.run_index('openclaw', listing)
        self.assertEqual([(s['session'], s['models']) for s in report['sessions']],
                         [('449e611e', ['anthropic/claude-opus-5-5'])])
        agents = self.base / 'agents'
        jsonl(agents / 'main' / 'sessions' / 'cccccccc.jsonl', [
            {'type': 'session', 'id': 'cccccccc-1', 'cwd': self.repo, 'timestamp': '2026-09-21T00:00:00Z'},
            {'type': 'model_change', 'provider': 'openai', 'modelId': 'gpt-5.6-sol', 'timestamp': '2026-09-21T00:00:01Z'},
            {'type': 'message', 'message': {'role': 'user', 'content': SECRET}, 'timestamp': '2026-09-21T00:00:02Z'}])
        self.assertEqual(self.run_index('openclaw', agents)['sessions'][0]['models'], ['openai/gpt-5.6-sol'])

    def test_window_and_unavailable_store(self):
        root = self.base / 'claude'
        jsonl(root / 'x' / 's.jsonl', [{'cwd': self.repo, 'timestamp': '2025-01-01T00:00:00Z', 'message': {'model': 'm'}}])
        self.assertEqual(self.run_index('claude-code', root)['sessions'], [])
        report = self.run_index('codex', self.base / 'absent')
        self.assertEqual(report['limitations'], [{'source': 'codex', 'reason': 'unavailable'}])

    def test_cli_fields_and_remote_mode(self):
        root = self.base / 'claude'
        jsonl(root / 'x' / 's.jsonl', [{'cwd': self.repo, 'sessionId': 'dddddddd', 'timestamp': '2026-12-14T00:00:00Z',
                                        'message': {'model': 'claude-opus-5-5'}}])
        # Remote mode: a fake `ssh` that runs the piped script locally.
        bindir = self.base / 'bin'; bindir.mkdir()
        fake = bindir / 'ssh'
        fake.write_text('#!/bin/sh\nshift 3\nexec "$@"\n'); fake.chmod(0o755)
        claw = bindir / 'openclaw'
        claw.write_text('#!/bin/sh\necho \'{"sessions": []}\'\n'); claw.chmod(0o755)
        env = {**os.environ, 'PATH': f'{bindir}:{os.environ["PATH"]}', 'HOME': str(self.base / 'remote-home')}
        (self.base / 'remote-home' / '.claude').mkdir(parents=True)
        shutil.copytree(root, self.base / 'remote-home' / '.claude' / 'projects')
        out = subprocess.run([sys.executable, str(CORE / 'tools' / 'session_ledger.py'), '--repo', self.repo,
                              '--since', '2026-12-01', '--until', '2026-12-31', '--store', f'codex={self.base}/none',
                              '--remote', 'hamilton', '--format', 'fields'],
                             env=env, capture_output=True, text=True, check=True).stdout
        self.assertIn('AI model(s): claude-opus-5-5', out)
        self.assertIn('Claude Code dddddddd', out)


def git(root, *args, env=None):
    return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True, text=True, env=env).stdout


REGISTRY = {
    'schema_version': 1,
    'project': {'title': 'Fixture', 'public_repository_url': None, 'codespace_url': None},
    'manuscript_paths': ['paper.tex'],
    'disclosure': {'status': 'active', 'model_record': 'Fixture record.'},
    'uses': ['proposing prose'], 'verification': ['The author reviewed every change.'],
    'tools': [{'name': 'OpenAI Codex', 'provider': 'OpenAI', 'model_versions': ['GPT-6 Astra'],
               'model_identifiers': ['gpt-6-astra']}],
}

BODY = ('{header}\n\nSummary\nFixture.\nAI model(s): {models}\nAI session(s): fixture 1\n\n'
        'What changed & why\n- x\n\nAlternatives considered\n- x\n\nDead ends & backtracks\n- x\n\n'
        'Open questions\n- x\n\nNext steps\n- x\n')


class HistoryDerivedDisclosure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name) / 'paper'; self.root.mkdir()
        git(self.root, 'init', '-q'); git(self.root, 'config', 'user.name', 'Fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        (self.root / 'provenance').mkdir()
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(REGISTRY, indent=2) + '\n')
        self.commit('paper.tex', 'Start', 'GPT-6 Astra (Codex)')
        self.cwd = os.getcwd(); os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.cwd); self.tmp.cleanup()

    def commit(self, path, header, models, env=None):
        target = self.root / path
        target.write_text((target.read_text() if target.exists() else '') + header + '\n')
        git(self.root, 'add', '-A')
        message = self.root.parent / 'msg.txt'
        message.write_text(BODY.format(header=header, models=models))
        git(self.root, 'commit', '-q', '--file', str(message), env=env)

    def registry(self):
        return json.loads((self.root / 'provenance' / 'ai-use.yml').read_text())

    def test_line_parsing(self):
        table = ai_disclosure.load_table()
        parse = lambda s: ai_disclosure.models_in_line(s, table)
        self.assertEqual(parse('Claude Opus 5.5 (anthropic/claude-opus-5-5) via OpenClaw subagent'),
                         [('anthropic/claude-opus-5-5', 'OpenClaw')])
        self.assertEqual(parse('DeepSeek V4 Flash (GitHub Copilot Chat); GPT-6 Astra (Codex)'),
                         [('deepseek-v4-flash', 'GitHub Copilot'), ('gpt-6-astra', 'OpenAI Codex')])
        self.assertEqual(parse('openai/gpt-6-astra (native Codex, inherited coordinator metadata).'),
                         [('openai/gpt-6-astra', 'OpenAI Codex')])
        self.assertEqual(parse('None for the manuscript text; codex-auto-review only'), [])
        self.assertEqual(parse('anthropic/claude-mythos-1 via Claude Code'), [('anthropic/claude-mythos-1', 'Claude Code')])

    def test_history_adds_models_and_check_detects_lag(self):
        self.commit('paper.tex', 'Claude edit', 'Claude Opus 5.5 (claude-opus-5-5)')
        self.commit('notes.txt', 'Non-manuscript', 'Qwen4 (qwen4:35b-a3b) via OpenCode')
        self.assertEqual(ai_disclosure.main(['--check']), 1)  # registry lags history
        self.assertEqual(ai_disclosure.main([]), 0)
        tools = {t['name']: t['model_identifiers'] for t in self.registry()['tools']}
        self.assertEqual(tools, {'OpenAI Codex': ['gpt-6-astra'], 'Claude Code': ['claude-opus-5-5']})
        statement = (self.root / 'provenance' / 'ai_use_statement.tex').read_text()
        self.assertIn('OpenAI Codex (GPT-6 Astra) and Claude Code (Claude Opus 5.5)', statement)
        self.assertEqual(ai_disclosure.main(['--check']), 0)

    def test_local_generator_is_delegated(self):
        tools = self.root / 'tools'; tools.mkdir()
        (tools / 'gen.py').write_text(
            'import sys, pathlib\n'
            'pathlib.Path("called.txt").write_text(" ".join(sys.argv[1:]))\n'
            'sys.exit(3 if "--check" in sys.argv else 0)\n')
        reg = self.registry(); reg['local_generator'] = 'tools/gen.py'
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(reg, indent=2) + '\n')
        self.assertEqual(ai_disclosure.main(['--check']), 3)
        self.assertEqual((self.root / 'called.txt').read_text(), '--check')
        self.assertEqual(ai_disclosure.main([]), 0)
        self.assertFalse((self.root / 'provenance' / 'ai_use_statement.tex').exists())
        reg['local_generator'] = '../outside.py'
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(reg, indent=2) + '\n')
        self.assertEqual(ai_disclosure.main(['--check']), 1)

    def test_default_wording_is_single_author(self):
        self.assertEqual(ai_disclosure.main([]), 0)
        statement = (self.root / 'provenance' / 'ai_use_statement.tex').read_text()
        self.assertIn(', the author used ', statement)
        self.assertIn('Every accepted change was reviewed by the author;', statement)

    def test_plural_authors_and_custom_responsibility(self):
        reg = self.registry()
        reg['wording'] = {'authors': 'plural',
                          'responsibility': 'The authors retain responsibility for final review; '
                                            'automated validation does not substitute for author approval.'}
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(reg, indent=2) + '\n')
        self.assertEqual(ai_disclosure.main([]), 0)
        tex = (self.root / 'provenance' / 'ai_use_statement.tex').read_text()
        md = (self.root / 'provenance' / 'AI_USE.md').read_text()
        self.assertIn(', the authors used ', tex)
        self.assertIn('does not substitute for author approval.', tex)
        self.assertNotIn('Every accepted change was reviewed', tex)
        self.assertIn('- The authors retain responsibility for the work.', md)
        reg['wording'] = {'authors': 'plural'}
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(reg, indent=2) + '\n')
        self.assertEqual(ai_disclosure.main([]), 0)
        tex = (self.root / 'provenance' / 'ai_use_statement.tex').read_text()
        self.assertIn('reviewed by the authors;', tex)
        self.assertIn('The authors take full responsibility', tex)

    def test_registry_attribution_is_kept(self):
        reg = self.registry()
        reg['tools'].append({'name': 'OpenClaw', 'provider': 'OpenClaw', 'model_versions': ['DeepSeek V4 Flash'],
                             'model_identifiers': ['deepseek/deepseek-v4-flash']})
        (self.root / 'provenance' / 'ai-use.yml').write_text(json.dumps(reg, indent=2) + '\n')
        self.commit('paper.tex', 'Worker', 'deepseek/deepseek-v4-flash (assistant); Codex gpt-6-astra worker')
        self.assertEqual(ai_disclosure.main([]), 0)
        tools = {t['name']: t['model_identifiers'] for t in self.registry()['tools']}
        self.assertEqual(tools['OpenAI Codex'], ['gpt-6-astra'])
        self.assertEqual(tools['OpenClaw'], ['deepseek/deepseek-v4-flash'])

    def test_unmapped_model_is_added_with_its_id(self):
        self.commit('paper.tex', 'New model', 'openai/gpt-7-nova via OpenClaw')
        self.assertEqual(ai_disclosure.main([]), 0)
        tool = next(t for t in self.registry()['tools'] if t['name'] == 'OpenClaw')
        self.assertEqual((tool['model_versions'], tool['model_identifiers']), (['gpt-7-nova'], ['openai/gpt-7-nova']))

    def test_pre_commit_hook_includes_pending_message(self):
        shared = self.root / '.agent' / 'shared'; (shared / 'tools').mkdir(parents=True)
        for name in ('ai_disclosure.py', 'ai_models.json', 'research_project.py', 'validate_process_log.py'):
            src = CORE / 'tools' / name
            (shared / 'tools' / name).write_text(src.read_text() if name != 'research_project.py'
                                                 else 'import sys\nsys.exit(0)\n')
        hooks = self.root / '.githooks'; hooks.mkdir()
        shutil.copy(CORE / 'templates' / 'hooks' / 'pre-commit', hooks / 'pre-commit')
        (hooks / 'pre-commit').chmod(0o755)
        git(self.root, 'config', 'core.hooksPath', '.githooks')
        git(self.root, 'add', '-A'); git(self.root, 'commit', '-q', '--no-verify', '-m', 'tooling')
        message = self.root.parent / 'pending.txt'
        message.write_text(BODY.format(header='Opus edit', models='anthropic/claude-opus-5-5 via OpenClaw'))
        env = {**os.environ, 'AI_DISCLOSURE_MESSAGE_FILE': str(message)}
        # Frozen (default): hook does not touch the disclosure.
        self.commit('paper.tex', 'Frozen edit', 'GPT-6 Astra (Codex)', env=env)
        self.assertFalse((self.root / 'provenance' / 'AI_USE.md').exists())
        git(self.root, 'config', 'research.manuscriptFreeze', 'false')
        (self.root / 'paper.tex').write_text('Opus edit\n'); git(self.root, 'add', 'paper.tex')
        git(self.root, 'commit', '-q', '--file', str(message), env=env)
        committed = git(self.root, 'show', '--name-only', '--format=', 'HEAD').split()
        self.assertIn('provenance/ai_use_statement.tex', committed)
        self.assertIn('provenance/ai-use.yml', committed)
        self.assertIn('Claude Opus 5.5', git(self.root, 'show', 'HEAD:provenance/ai_use_statement.tex'))
        self.assertEqual(git(self.root, 'status', '--short'), '')
        self.assertEqual(ai_disclosure.main(['--check']), 0)  # CI view agrees after the commit


if __name__ == '__main__':
    unittest.main()
