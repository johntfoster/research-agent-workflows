"""Tests for tools/preprint_site/texbreaks.py (exact PDF line breaks)."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / 'tools' / 'preprint_site'))
import texbreaks as tb  # noqa: E402

W, S, B = 30785865, 717619, 1441792      # textwidth, 10.95pt, 13.6pt in sp


def line(text, **kw):
    d = {'text': text, 'width': W, 'shift': 0, 'indent': 0, 'hyphen': False,
         'math_split': False, 'last': False, 'starts_in_math': False, 'size': S, 'baselineskip': B}
    d.update(kw)
    return d


def para(*lines, group=''):
    lines = list(lines)
    lines[-1]['last'] = True
    return {'group': group, 'lines': lines}


class ApplyTests(unittest.TestCase):
    def test_lines_tags_and_indent(self):
        body = ('<p class="indent" >   One two <a href="#x" id="r1">three four</a> five six seven.</p>\n'
                '<div class="figure"><p class="noindent">Not body text.</p></div>')
        paras = [para(line('One two three', indent=1114112), line('four five'), line('six seven.'))]
        out, stats, typo = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1)
        self.assertEqual(stats['lines'], 3)
        self.assertIn('class="indent tex-lines"', out)
        self.assertIn('<span class="tl" style="text-indent:', out)
        # The link spanning a line end is closed and reopened without its id.
        self.assertIn('three</a></span><span class="tl"><a href="#x"> four</a>', out)
        self.assertIn('five</span><span class="tl last"> six seven.</span></p>', out)
        self.assertEqual(out.count('id="r1"'), 1)
        self.assertAlmostEqual(typo['textwidth_pt'], 468.0, places=1)
        self.assertAlmostEqual(typo['font_size_pt'], 10.909, places=2)

    def test_hyphenation_adds_hyphen_and_dash_does_not(self):
        body = '<p class="noindent">A deformation of Khristianovic&#x2013;Geertsma type here.</p>'
        paras = [para(line('A defor-', hyphen=True), line('mation of Khristianovic--', hyphen=True),
                      line('Geertsma type here.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1)
        self.assertIn('defor<span class="hy">-</span></span><span class="tl">mation', out)
        self.assertIn('Khristianovic&#x2013;</span><span class="tl last">Geertsma', out)

    def test_inline_math_is_one_token(self):
        body = '<p class="noindent">Let \\(a &lt; b\\) hold, and \\(c\\) too.</p>'
        paras = [para(line('Let ⟨m⟩ hold,'), line('and ⟨m⟩ too.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1)
        self.assertIn('hold,</span><span class="tl last"> and', out)
        self.assertIn('\\(a &lt; b\\)', out)

    def test_paragraphs_left_to_reflow(self):
        body = ('<p class="noindent">Alpha beta gamma delta.</p>'
                '<p class="noindent">Epsilon zeta eta theta.</p>'
                '<p class="noindent">Iota kappa lambda mu.</p>')
        paras = [para(line('Alpha beta', math_split=True), line('gamma delta.', starts_in_math=True)),
                 para(line('Epsilon zeta'), line('rho theta.')),
                 para(line('Iota kappa', width=W - 10), line('lambda mu.', width=W - 10))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 0)
        self.assertNotIn('tex-lines', out)
        self.assertEqual(stats['skipped'].get('words not matched'), 1)
        self.assertEqual(stats['skipped'].get('line break inside inline math'), 1)
        self.assertEqual(stats['skipped'].get('not body text'), 1)

    def test_display_split_paragraph(self):
        body = ('<p class="indent">Before the display we have words.</p>'
                '<div class="eqblock" id="eq:a">\\begin {equation} x \\end {equation}</div>'
                '<p class="cont">and after it more.</p>')
        paras = [para(line('Before the display'), line('we have words.'), group='math_shift'),
                 para(line('and after it more.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 2)
        self.assertIn('display</span><span class="tl last"> we', out)


@unittest.skipUnless(shutil.which('lualatex') and shutil.which('pdftotext'), 'needs LuaLaTeX')
class CaptureTests(unittest.TestCase):
    def test_capture_matches_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            words = ' '.join(['incomprehensibilities'] * 3 + ['word'] * 60)
            (root / 'main.tex').write_text(
                '\\documentclass{article}\\usepackage{fontspec}\\begin{document}\n'
                f'{words} with $a+b=c$ inline and an en--dash.\n\n{words}\n\\end{{document}}\n')
            build = root / 'build'
            build.mkdir()
            subprocess.run(['lualatex', '-interaction=nonstopmode', '-output-directory=build', 'main.tex'],
                           cwd=root, capture_output=True, check=True)
            paras, check = tb.capture(root, 'main.tex', build)
            self.assertTrue(check['compared'] and check['identical'], check)
            main = [p for p in paras if p['group'] in tb.MAIN_GROUPS]
            self.assertEqual(len(main), 2)
            self.assertGreater(len(main[0]['lines']), 2)
            text = ' '.join(ln['text'] for ln in main[0]['lines'])
            self.assertIn('⟨m⟩', text)
            self.assertNotIn('a+b', text)
            self.assertTrue(main[0]['lines'][-1]['last'])


if __name__ == '__main__':
    unittest.main()
