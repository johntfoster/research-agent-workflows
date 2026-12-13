"""Tests for tools/preprint_site against a minimal fixture paper (no TeX needed)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
TOOLS = CORE / 'tools' / 'preprint_site'

BODY = '''<div class="abstract"><p>Abstract.</p></div>
<p>See <a class="eqref" href="#eq:energy">(1)</a>.</p>
</p><div class="eqblock" id="eq:energy" data-label="eq:energy">\\begin {equation} W=\\tfrac12 k x^2 \\tag {1}\\label {eq:energy} \\end {equation}</div><p class="cont">
<span class="lbl" id="fig:plot"></span>
<p class="bibitem" ><span class="biblabel">[1]</span><a id="Xkey"></a>A. Author. Title.</p>
'''


class PreprintSiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'paper'
        r = self.root
        (r / 'site' / 'manuscript').mkdir(parents=True)
        (r / 'site' / 'data').mkdir()
        (r / 'src').mkdir()
        (r / 'checks').mkdir()
        (r / 'site' / 'site.json').write_text(json.dumps({
            'repository': 'https://github.com/example/paper',
            'brand': 'Fixture paper',
            'code': {'name': 'Fixture code', 'label': 'C++', 'dirs': ['src'], 'suffixes': ['.cpp']},
        }))
        (r / 'site' / 'manuscript' / 'body.html').write_text(BODY)
        (r / 'site' / 'manuscript' / 'main.pdf').write_bytes(b'%PDF-1.4\n')
        (r / 'site' / 'manuscript' / 'meta.json').write_text(json.dumps({
            'title': 'Fixture', 'author': 'A. Author',
            'authors': [{'name': 'A. Author', 'affiliations': ['1'], 'email': None}],
            'affiliations': {'1': 'Somewhere'}, 'labels': {'eq:energy': '1', 'fig:plot': '1'},
            'macros': {}}))
        (r / 'main.tex').write_text('\\documentclass{article}\n\\begin{document}\n\\include{sec}\n\\end{document}\n')
        (r / 'sec.tex').write_text('\\begin{equation} W \\label{eq:energy} \\end{equation}\n')
        (r / 'src' / 'energy.cpp').write_text('int a;\ndouble energy(double k, double x) { return 0.5*k*x*x; }\n')
        (r / 'checks' / 'proof.py').write_text("import sympy as s\nchecks = {}\nchecks['energy'] = 0\n")
        (r / 'site' / 'data' / 'equation-anchors.json').write_text(json.dumps({'equations': [
            {'label': 'eq:energy', 'implementations': [
                {'file': 'src/energy.cpp', 'line': 2, 'object': 'energy',
                 'anchor_text': 'double energy(double k, double x) { return 0.5*k*x*x; }'}]}]}))
        self.write_checks("checks['energy']")
        ex = r / 'examples' / 'plot'
        ex.mkdir(parents=True)
        (ex / 'example.json').write_text(json.dumps({
            'id': 'plot', 'title': 'Plot', 'labels': ['fig:plot'], 'status': 'complete',
            'files': [{'path': 'checks/proof.py', 'role': 'script'}]}))
        (ex / 'README.md').write_text('# Plot\n')
        subprocess.run(['git', 'init', '-q'], cwd=r, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write_checks(self, anchor):
        (self.root / 'site' / 'data' / 'derivation-checks.json').write_text(json.dumps({'scripts': [{
            'script': 'checks/proof.py', 'title': 'Proof', 'run': 'python3 checks/proof.py',
            'checks': [{'name': 'Energy', 'anchor_text': anchor, 'labels': ['eq:energy'],
                        'statement': 'Energy identity.'}]}]}))

    def run_tool(self, script, *args):
        return subprocess.run([sys.executable, str(TOOLS / script), *args], cwd=self.root,
                              capture_output=True, text=True)

    def build(self):
        out = self.root / 'out'
        res = self.run_tool('build_site.py', '--output', str(out))
        return res, out

    def test_full_build(self):
        res, out = self.build()
        self.assertEqual(res.returncode, 0, res.stderr)
        checks = json.loads((out / 'data' / 'derivation-checks.json').read_text())
        self.assertEqual(checks[0]['line'], 3)
        self.assertEqual(json.loads((out / 'data' / 'site.json').read_text())['code_label'], 'C++')
        index = (out / 'index.html').read_text()
        for text in ('<b>C++</b>', '<b>SymPy</b>', '<b>RUN</b>', 'Reproduce', 'Fixture paper'):
            self.assertIn(text, index)
        files = {f['path'] for f in json.loads((out / 'data' / 'files.json').read_text())}
        self.assertTrue({'src/energy.cpp', 'checks/proof.py'} <= files)
        for asset in ('manuscript.js', 'style.css', 'vendor/tex-svg.js', 'vendor/THIRD_PARTY.md'):
            self.assertTrue((out / 'static' / asset).is_file(), asset)
        self.assertTrue((out / 'reproduce' / 'plot.html').is_file())

    def test_site_static_overlay(self):
        (self.root / 'site' / 'static').mkdir()
        (self.root / 'site' / 'static' / 'extra.css').write_text('body{}')
        res, out = self.build()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((out / 'static' / 'extra.css').is_file())
        self.assertTrue((out / 'static' / 'manuscript.js').is_file())

    def test_missing_or_repeated_derivation_anchor_fails(self):
        for anchor in ('not in the script', 'checks'):
            self.write_checks(anchor)
            res, _ = self.build()
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('derivation checks', res.stderr)

    def test_unknown_derivation_label_fails(self):
        data = self.root / 'site' / 'data' / 'derivation-checks.json'
        spec = json.loads(data.read_text())
        spec['scripts'][0]['checks'][0]['labels'] = ['eq:missing']
        data.write_text(json.dumps(spec))
        res, _ = self.build()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('eq:missing', res.stderr)

    def test_without_examples_or_checks(self):
        shutil.rmtree(self.root / 'examples')
        (self.root / 'site' / 'data' / 'derivation-checks.json').unlink()
        res, out = self.build()
        self.assertEqual(res.returncode, 0, res.stderr)
        index = (out / 'index.html').read_text()
        self.assertNotIn('<b>RUN</b>', index)
        self.assertNotIn('<b>SymPy</b>', index)
        self.assertNotIn('reproduce/index.html', index)

    def test_missing_config_is_reported(self):
        (self.root / 'site' / 'site.json').unlink()
        res, _ = self.build()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('site.json', res.stderr)

    def test_anchor_check(self):
        res = self.run_tool('refresh_anchors.py', '--check')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_render_helpers(self):
        code = r'''
import json, render_manuscript as r
raw = ('<body><div class="maketitle"><h2>T</h2><div class="author">A</div></div>'
       '<p>Text \\begin {align} a \\label {eq:a} \\\\ b \\label {eq:b} \\end {align}</p></body>')
body = r.postprocess(raw, "T")
dois = r.bib_dois("@article{key,\n title={X},\n doi={10.1000/xyz}\n}\n")
linked, n = r.link_dois('<p class="bibitem" ><a id="Xkey"></a>A.</p>', dois)
print(json.dumps({"body": body, "dois": dois, "n": n, "linked": linked}))
'''
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(self.root), 'PYTHONPATH': str(TOOLS)}
        res = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertNotIn('maketitle', out['body'])
        self.assertIn('class="eqblock" id="eq:a"', out['body'])
        self.assertIn('<span class="lbl" id="eq:b"', out['body'])
        self.assertEqual(out['dois'], {'key': '10.1000/xyz'})
        self.assertEqual(out['n'], 1)
        self.assertIn('https://doi.org/10.1000/xyz', out['linked'])


if __name__ == '__main__':
    unittest.main()
