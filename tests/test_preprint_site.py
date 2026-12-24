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
        # The preview's Ask feature is local only: nothing of it reaches the published site.
        for f in out.rglob('*'):
            if f.is_file() and f.suffix in ('.html', '.js', '.css', '.json'):
                text = f.read_text(errors='replace')
                for marker in ('__preview/', '/__ask', 'preview-ask', 'ask_router', 'questions.jsonl'):
                    self.assertNotIn(marker, text, f'{marker} in {f.relative_to(out)}')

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
       '<p>Text \\begin {align} a \\label {eq:a} \\\\ b \\label {eq:b} \\end {align}</p>'
       '<div class="footnotes"><p>     <a\nhref="#kt-1" id="tk-1"><span class="thank-mark">*</span></a>Email</p></div></body>')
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
        self.assertNotIn('#kt-1', out['body'])  # title footnote and its back-link are removed
        self.assertNotIn('footnotes', out['body'])
        self.assertIn('class="eqblock" id="eq:a"', out['body'])
        self.assertIn('<span class="lbl" id="eq:b"', out['body'])
        self.assertEqual(out['dois'], {'key': '10.1000/xyz'})
        self.assertEqual(out['n'], 1)
        self.assertIn('https://doi.org/10.1000/xyz', out['linked'])

    def test_tabular_rules(self):
        # tex4ht output for \toprule, a two-column \cmidrule header, \midrule and \bottomrule.
        table = ('<table id="TBL-1" class="tabular"><colgroup><col /><col /><col /></colgroup>'
                 '<tr id="TBL-1-1-"><td id="TBL-1-1-1">a</td><td colspan="2" id="TBL-1-1-2">b</td></tr>'
                 '<tr id="TBL-1-2-"><td id="TBL-1-2-1"></td><td colspan="2" id="TBL-1-2-2">'
                 '<span class="cmidrule"><!-- enable post-processing of cmidrule--></span></td></tr>'
                 '<tr id="TBL-1-3-"><td id="TBL-1-3-1">x</td><td id="TBL-1-3-2">y</td><td id="TBL-1-3-3">z</td></tr>'
                 '<tr id="TBL-1-4-"><td id="TBL-1-4-1">1</td><td id="TBL-1-4-2">2</td><td id="TBL-1-4-3">3</td></tr>'
                 '<tr id="TBL-1-5-"><td id="TBL-1-5-1">  </td></tr></table>')
        css = ('tr#TBL-1-1- {border-top:0.12263em solid #000;}\n'
               'td#TBL-1-2-2{border-bottom:0.04597em solid #000}\n'
               'tr#TBL-1-3- {border-bottom:0.07664em solid #000}\n'
               'tr#TBL-1-4- {border-bottom:0.12263em solid #000}\n')
        code = 'import json, sys, render_manuscript as r; a = json.load(sys.stdin); print(r.tabular_rules(*a))'
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(self.root), 'PYTHONPATH': str(TOOLS)}
        res = subprocess.run([sys.executable, '-c', code], input=json.dumps([table, css]),
                             capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = res.stdout
        self.assertIn('<tr class="rt-heavy" id="TBL-1-1-">', out)
        self.assertIn('<tr class="cmidrules"><td></td><td colspan="2"><span class="cmid"></span></td></tr>', out)
        self.assertIn('<tr class="rb-light" id="TBL-1-3-">', out)
        self.assertIn('<tr class="rb-heavy" id="TBL-1-4-">', out)
        self.assertNotIn('TBL-1-2-', out)
        self.assertNotIn('TBL-1-5-', out)


    @unittest.skipUnless(shutil.which('pdftocairo') and shutil.which('pdfinfo') and shutil.which('extractbb'),
                         'needs poppler and extractbb')
    def test_pgf_figure_is_taken_from_its_pdf(self):
        r = self.root
        (r / 'build' / 'fig').mkdir(parents=True)
        (r / 'build' / 'fig' / 'plot.pgf').write_text('%% pgf\n\\begingroup\\endgroup\n')
        mk = ("import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt; "
              "f = plt.figure(figsize=(6.5, 2.6)); f.savefig('build/fig/plot.pdf')")
        subprocess.run([sys.executable, '-c', mk], cwd=r, check=True)
        (r / 'main.tex').write_text('\\documentclass{article}\n\\begin{document}\n\\input{sec}\n\\end{document}\n')
        (r / 'sec.tex').write_text('\\begin{figure}\\import{build/fig/}{plot.pgf}\\input{build/fig/plot.pgf}\\end{figure}\n')
        code = r'''
import json, tempfile, render_manuscript as r
from pathlib import Path
stage = Path(tempfile.mkdtemp()); (stage / "fig").mkdir(); r.OUT.mkdir(parents=True, exist_ok=True); (r.OUT / "fig").mkdir(exist_ok=True)
figures = []
text = r.prepare_source((r.ROOT / "sec.tex").read_text(), {}, stage, figures)
print(json.dumps({"text": text, "figures": figures, "sections": r.active_sections((r.ROOT / "main.tex").read_text()),
                  "files": [str(p.relative_to(r.ROOT)) for p in r.figure_files(["sec"])],
                  "svg": (r.OUT / "fig" / "plot.svg").is_file()}))
'''
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'PYTHONPATH': str(TOOLS)}
        res = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, cwd=r)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out['sections'], ['sec'])
        self.assertEqual(out['text'].count('\\includegraphics[width=469.75pt]{fig/plot.png}'), 2)
        self.assertNotIn('.pgf', out['text'])
        self.assertEqual(out['figures'][0]['svg'], 'fig/plot.svg')
        self.assertTrue(out['svg'])
        self.assertIn('build/fig/plot.pdf', out['files'])
        # A PGF figure whose PDF is missing stops the render with a clear message.
        (r / 'build' / 'fig' / 'plot.pdf').unlink()
        res = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, cwd=r)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('texfig.save()', res.stderr)

    def test_input_macros_and_equation_crefs(self):
        r = self.root
        cfg = json.loads((r / 'site' / 'site.json').read_text())
        cfg.update({'main_tex': 'paper/main.tex', 'macros_tex': 'paper/defs.tex',
                    'input_macros': {'paperinput': 'paper/', 'figureinput': 'figures/'}})
        (r / 'site' / 'site.json').write_text(json.dumps(cfg))
        (r / 'paper' / 'sections').mkdir(parents=True)
        (r / 'notes').mkdir()
        (r / 'paper' / 'main.tex').write_text(
            '\\newcommand{\\paperinput}[1]{\\IfFileExists{paper/#1}{\\input{paper/#1}}{\\input{#1}}}\n'
            '\\paperinput{defs.tex}\n\\begin{document}\n\\paperinput{sections/a.tex}\n'
            '\\paperinput{../notes/b.tex}\n\\end{document}\n')
        (r / 'paper' / 'defs.tex').write_text('\\newcommand{\\x}{x}\n')
        (r / 'paper' / 'sections' / 'a.tex').write_text(
            'See \\cref{eq:energy}, \\Cref{eq:energy} and \\ref{eq:energy}.\n'
            'In \\cref{app:x}, \\Cref{app:x} and \\cref{sec:y}.\n')
        (r / 'notes' / 'b.tex').write_text('Notes.\n')
        code = r'''
import json, tempfile, render_manuscript as r
from pathlib import Path
main = (r.ROOT / "paper/main.tex").read_text()
text = r.prepare_source((r.ROOT / "paper/sections/a.tex").read_text(), {"eq:energy": "4", "app:x@cref": "[appendix][2][2147483647]B", "sec:y@cref": "[section][1][]1"}, Path(tempfile.mkdtemp()), [])
print(json.dumps({"sections": r.active_sections(main), "macros": r.MACROS,
                  "wrapper": r.expand_input_macros(main), "text": text}))
'''
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'PYTHONPATH': str(TOOLS)}
        res = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, cwd=r)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out['sections'], ['paper/sections/a', 'notes/b'])
        self.assertEqual(out['macros'], 'paper/defs')
        self.assertIn('\\input{paper/defs}\n', out['wrapper'])
        self.assertIn('\\newcommand{\\paperinput}[1]', out['wrapper'])
        self.assertEqual(out['text'], 'See equation~\\eqref{eq:energy}, Equation~\\eqref{eq:energy} and 4.\n'
                         'In appendix~\\ref{app:x}, Appendix~\\ref{app:x} and \\cref{sec:y}.\n')

    def test_natbib_citations_and_printed_dois_get_shared_markup(self):
        body = ('<p>Ratio [<a\nhref="#Xbiot">3</a>] and [<a\nhref="#Xa">8</a>, <a\nhref="#Xb">9</a>, Eqs. (35)–(39)]. '
                'Kept <span class="cite">[<a\nhref="#Xc">1</a>]</span>.</p>\n'
                '<p class="bibitem" ><span class="biblabel">\n <a\n id="Xbiot"></a>[3] </span>Biot. 1957.\n'
                '    <a\nhref="https://dx.doi.org/10.1115/1.4011606" >10.1115/1.4011606</a>.\n    </p>\n'
                '<p class="bibitem" ><span class="biblabel">\n <a\n id="Xa"></a>[8] </span>Coussy. 2004.</p>\n')
        code = ('import json, sys, render_manuscript as r; b = sys.stdin.read(); '
                'b = r.mark_citations(b); print(json.dumps(r.link_dois(b, {"a": "10.1/x"})))')
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(self.root), 'PYTHONPATH': str(TOOLS)}
        res = subprocess.run([sys.executable, '-c', code], input=body, capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        out, linked = json.loads(res.stdout)
        self.assertIn('<span class="cite">[<a\nhref="#Xbiot">3</a>]</span>', out)
        self.assertIn('<span class="cite">[<a\nhref="#Xa">8</a>, <a\nhref="#Xb">9</a>, Eqs. (35)–(39)]</span>', out)
        self.assertEqual(out.count('<span class="cite">[<a\nhref="#Xc">'), 1)
        self.assertNotIn('<span class="cite"><span class="cite">', out)
        self.assertIn('<a class="doi" href="https://doi.org/10.1115/1.4011606">doi:10.1115/1.4011606</a>', out)
        self.assertNotIn('dx.doi.org', out)
        self.assertIn('<a class="doi" href="https://doi.org/10.1/x">doi:10.1/x</a></p>', out)
        self.assertEqual(linked, 2)

    def test_texfig_audit_follows_site_input_macros(self):
        r = self.root
        cfg = json.loads((r / 'site' / 'site.json').read_text())
        cfg.update({'main_tex': 'paper/main.tex', 'input_macros': {'paperinput': 'paper/', 'figureinput': 'figures/'}})
        (r / 'site' / 'site.json').write_text(json.dumps(cfg))
        (r / 'paper' / 'sections').mkdir(parents=True)
        (r / 'figures').mkdir()
        (r / 'paper' / 'main.tex').write_text(
            '\\newcommand{\\figureinput}[1]{\\input{figures/#1}}\n\\begin{document}\n'
            '\\paperinput{sections/a.tex}\n\\end{document}\n')
        (r / 'paper' / 'sections' / 'a.tex').write_text('\\figureinput{plot.pgf}\n')
        (r / 'figures' / 'plot.pgf').write_text('%% pgf\n')
        res = subprocess.run([sys.executable, str(CORE / 'tools' / 'figures' / 'texfig.py'), '--audit'],
                             cwd=r, capture_output=True, text=True, env={**os.environ, 'TEXFIG_ROOT': str(r)})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn('STALE    figures/plot.pgf', res.stdout)
        self.assertIn('1 nonconforming figure(s)', res.stdout)

    def test_audit_site_reports_missing_features(self):
        r = self.root
        (r / 'build').mkdir()
        (r / 'build' / 'main.aux').write_text('\\newlabel{eq:energy}{{1}{1}}\n\\newlabel{fig:plot}{{1}{1}}\n'
                                              '\\newlabel{tab:other}{{1}{2}}\n')
        res = subprocess.run([sys.executable, str(TOOLS / 'audit_site.py')], cwd=r, capture_output=True, text=True,
                             env={**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'TEXFIG_ROOT': str(r)})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        out = res.stdout
        self.assertRegex(out, r'FAIL\s+PDF line breaks')
        self.assertRegex(out, r'FAIL\s+SITE_GOAL\.md')
        self.assertRegex(out, r'FAIL\s+deployment')
        self.assertRegex(out, r'FAIL\s+RUN notes.*no example for tab:other')
        self.assertRegex(out, r'ok\s+equation numbers')
        self.assertRegex(out, r'FAIL\s+title block\s+3 canonical affiliation')
        self.assertIn('failing feature(s)', out)

    def test_texfig_audit_flags_scaled_opaque_untracked_and_stale(self):
        sys.path.insert(0, str(CORE / 'tools' / 'figures'))
        import texfig
        body = '\\pgfpathrectangle{}{}%\n\\pgfusepath{use as bounding box, clip}%\n'
        self.assertTrue(texfig.opaque(body + '\\pgfusepath{fill}%\n'))
        self.assertFalse(texfig.opaque(body + '\\pgfusepath{}%\n\\pgfusepath{fill}%\n'))
        r = self.root
        subprocess.run(['git', 'init', '-q', str(r)], check=True)
        (r / 'figures').mkdir()
        for name in ('a', 'b'):
            (r / 'figures' / f'{name}.pgf').write_text(texfig.MARKER + body + '\\pgfusepath{}%\n')
            (r / 'figures' / f'{name}.pdf').write_bytes(b'%PDF-1.4\n')
        (r / 'main.tex').write_text('\\begin{document}\n\\resizebox{\\textwidth}{!}{\\import{figures/}{a.pgf}}\n'
                                    '\\import{figures/}{b.pgf}\n\\end{document}\n')
        res = subprocess.run([sys.executable, str(CORE / 'tools' / 'figures' / 'texfig.py'), '--audit'],
                             cwd=r, capture_output=True, text=True, env={**os.environ, 'TEXFIG_ROOT': str(r)})
        self.assertIn('SCALED   figures/a.pgf', res.stdout)
        self.assertIn('UNTRACKED figures/b.pgf', res.stdout)
        self.assertEqual(res.returncode, 1)

    def test_audit_requires_listed_sympy_checks_and_macro_file(self):
        r = self.root
        (r / 'main.tex').write_text('\\documentclass{article}\n\\newcommand{\\tr}{\\operatorname{tr}}\n'
                                    '\\begin{document}\n\\include{sec}\n\\end{document}\n')
        (r / 'site' / 'data' / 'derivation-checks.json').write_text(json.dumps({'scripts': []}))
        subprocess.run(['git', 'init', '-q', str(r)], check=True)
        subprocess.run(['git', 'add', 'checks/proof.py'], cwd=r, check=True)
        out = subprocess.run([sys.executable, str(TOOLS / 'audit_site.py')], cwd=r, capture_output=True, text=True,
                             env={**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'TEXFIG_ROOT': str(r)}).stdout
        self.assertRegex(out, r'FAIL\s+macro file\s+notation macros defined in main.tex')
        self.assertRegex(out, r'FAIL\s+SymPy notes\s+no symbolic derivation check')
        self.assertRegex(out, r'FAIL\s+SymPy notes\s+1 SymPy scripts not listed')
        (r / 'site' / 'data' / 'derivation-checks.json').write_text(json.dumps(
            {'scripts': [], 'excluded': [{'script': 'checks/proof.py', 'reason': 'fixture'}]}))
        out = subprocess.run([sys.executable, str(TOOLS / 'audit_site.py')], cwd=r, capture_output=True, text=True,
                             env={**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'TEXFIG_ROOT': str(r)}).stdout
        self.assertNotRegex(out, r'not listed')

    def test_preamble_macros_reach_mathjax(self):
        r = self.root
        (r / 'main.tex').write_text(
            '\\documentclass{article}\n\\newcommand{\\tr}{\\operatorname{tr}}\n'
            '\\newcommand{\\pder}[2]{\\frac{\\partial #1}{\\partial #2}} % comment\n'
            '\\renewcommand{\\boldsymbol}[1]{\\symbf{#1}}\n\\makeatletter\\newcommand{\\x}{\\@x}\\makeatother\n'
            '\\begin{document}\n\\newcommand{\\late}{y}\n\\end{document}\n')
        code = ('from texmacros import manuscript_defs, mathjax_macros; import json; '
                'print(json.dumps(mathjax_macros(manuscript_defs())))')
        out = subprocess.run([sys.executable, '-c', code], cwd=r, capture_output=True, text=True, check=True,
                             env={**os.environ, 'PREPRINT_SITE_ROOT': str(r), 'PYTHONPATH': str(TOOLS)}).stdout
        macros = json.loads(out)
        self.assertEqual(macros['tr'], '\\operatorname{tr}')
        self.assertEqual(macros['pder'], ['\\frac{\\partial #1}{\\partial #2}', 2])
        for absent in ('boldsymbol', 'x', 'late'):
            self.assertNotIn(absent, macros)

    def test_audit_title_block_accepts_canonical_and_rejects_plain_author(self):
        import re as _re
        block = (CORE / 'templates' / 'paper' / 'title-block.tex').read_text()
        affils = {k: v.replace('\\&', '&') for k, v in
                  _re.findall(r'^\\affil\[(\d+)\]\{(.*)\}$', block, _re.M)}
        self.assertEqual(len(affils), 3)
        meta_file = self.root / 'site' / 'manuscript' / 'meta.json'
        env = {**os.environ, 'PREPRINT_SITE_ROOT': str(self.root), 'TEXFIG_ROOT': str(self.root)}
        for authors, aff, want in (
                ([{'name': 'John T. Foster', 'affiliations': list(affils)}], affils, r'ok\s+title block'),
                ([{'name': 'John T. Foster', 'affiliations': []}], {}, r'FAIL\s+title block\s+authors without')):
            meta = json.loads(meta_file.read_text())
            meta.update(authors=authors, affiliations=aff)
            meta_file.write_text(json.dumps(meta))
            out = subprocess.run([sys.executable, str(TOOLS / 'audit_site.py')], cwd=self.root,
                                 capture_output=True, text=True, env=env).stdout
            self.assertRegex(out, want)

    def test_texfig_pgf_is_self_contained(self):
        sys.path.insert(0, str(CORE / 'tools' / 'figures'))
        import texfig
        f = self.root / 'x.pgf'
        f.write_text('%% Creator: Matplotlib\n%%\n\\begingroup%\n\\endgroup%\n')
        texfig._self_contained(f)
        texfig._self_contained(f)
        text = f.read_text()
        self.assertEqual(text.count('\\providecommand{\\mathdefault}[1]{#1}%'), 1)
        self.assertTrue(text.index('\\providecommand') < text.index('\\begingroup'))
        self.assertAlmostEqual(texfig.size(1.0, 0.5)[0], 469.755 / 72.27)

if __name__ == '__main__':
    unittest.main()
