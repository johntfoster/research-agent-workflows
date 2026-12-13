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
                '<h3 class="sectionHead">2 Iota kappa</h3>'
                '<p class="noindent">Nu xi omicron pi.</p>')
        paras = [para(line('Alpha beta', math_split=True), line('gamma delta.', starts_in_math=True)),
                 para(line('Epsilon zeta'), line('rho theta.')),
                 para(line('2 Iota kappa', size=S + 100)),
                 para(line('Nu xi', shift=10, width=W - 10), line('omicron pi.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 0)
        self.assertNotIn('tex-lines', out)
        self.assertEqual(stats['skipped'].get('words not matched'), 1)
        self.assertEqual(stats['skipped'].get('line break inside inline math'), 1)
        self.assertEqual(stats['skipped'].get(
            'not in an HTML text block (heading, title, table, bibliography)'), 1)
        self.assertEqual(stats['skipped'].get('measure varies within the paragraph'), 1)

    def test_display_split_paragraph(self):
        body = ('<p class="indent">Before the display we have words.</p>'
                '<div class="eqblock" id="eq:a">\\begin {equation} x \\end {equation}</div>'
                '<p class="cont">and after it more.</p>')
        paras = [para(line('Before the display'), line('we have words.'), group='math_shift'),
                 para(line('and after it more.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 2)
        self.assertIn('display</span><span class="tl last"> we', out)


class MeasureTests(unittest.TestCase):
    """Captions, list items and the abstract are set to their own measure."""

    def test_caption_item_and_abstract(self):
        body = ('<div class="abstract"><h3 class="abstracttitle">Abstract</h3>'
                '<p class="noindent"><span class="cmr-10">We extend the model</span>\n'
                '<span class="cmr-10">to two fluids.</span></p></div>'
                '<p class="indent">Body text here.</p>'
                '<ol class="enumerate1"><li class="enumerate" id="x1">'
                '<p class="noindent">first item text\n</p></li></ol>'
                '<div class="figure"><img src="a.png"/><div class="caption"\n>'
                '<span class="id">Figure 1: </span><span class="content">A caption of two '
                'lines.</span></div></div>')
        Wa, X = W - 2 * 1794047, 1794047
        paras = [para(line('We extend the', width=Wa, shift=X, indent=983040, size=655360,
                           baselineskip=786432), line('model to two fluids.', width=Wa, shift=X,
                                                     size=655360, baselineskip=786432)),
                 para(line('Body text here.')),
                 para(line('first item text', width=W - X, shift=X,
                           label={'text': '1.', 'sep': 357494})),
                 para(line('Figure 1: A caption'), line('of two lines.'))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1)
        self.assertEqual(stats['other_blocks']['abstract'], {'set': 1, 'lines': 2, 'in_html': 1})
        self.assertEqual(stats['other_blocks']['item'], {'set': 1, 'lines': 1, 'in_html': 1})
        self.assertEqual(stats['other_blocks']['caption'], {'set': 1, 'lines': 2, 'in_html': 1})
        self.assertIn('<p class="noindent tex-lines tl-measure" style="--tl-w:413.455pt;'
                      '--tl-x:27.273pt;--tl-size:9.963pt;--tl-lh:11.955pt"><span class="tl" '
                      'style="text-indent:14.944pt">', out)
        self.assertIn('data-tl-label="1."', out)
        self.assertIn('--tl-sep:5.435pt', out)
        self.assertIn('<div class="caption tex-lines tl-measure" style="--tl-w:468.000pt;--tl-x:0.000pt;',
                      out)
        self.assertIn('A caption</span></span><span class="tl last"><span class="content"> of two', out)
        # body paragraphs at the body measure carry no measure
        self.assertIn('<p class="indent tex-lines"><span class="tl last">', out)


class MathBreakTests(unittest.TestCase):
    """A line break inside inline math splits the formula in the HTML."""

    def tail(self, glyphs, font, char):
        return {'glyphs': glyphs, 'font': font, 'char': char}

    def test_relation_split(self):
        body = '<p class="noindent">Then \\(\\bar p_g=\\bar p_w+\\gamma \'(S_g)\\) holds here.</p>'
        paras = [para(line('Then ⟨m⟩', math_split=True, math_tail=self.tail(4, 'cmr10', 61)),
                      line('holds here.', starts_in_math=True, math_head={'glyphs': 10, 'space': True}))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1, stats)
        self.assertIn('Then \\(\\bar p_g=\\)<span class="msp thick"></span></span>'
                      '<span class="tl last">\\(\\bar p_w+\\gamma \'(S_g)\\) holds', out)

    def test_binary_split_keeps_space_and_punctuation(self):
        body = '<p class="noindent">flow \\(S_f(\\lambda -1)^3h^3\\), which is.</p>'
        paras = [para(line('flow ⟨m⟩', math_split=True, math_tail=self.tail(5, 'cmsy10', 0)),
                      line(', which is.', starts_in_math=True, math_head={'glyphs': 6, 'space': False}))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 1, stats)
        self.assertIn('\\(S_f(\\lambda \\:-\\)<span class="msp med"></span></span>'
                      '<span class="tl last">\\(1)^3h^3\\), which', out)

    def test_choose_split_by_glyph_count(self):
        src = '4\\sqrt {1-\\xi ^2}+2\\xi ^2\\ln [(1-\\sqrt {1-\\xi ^2})/(1+\\sqrt {1-\\xi ^2})]'
        kind, s, e = tb.choose_split(src, self.tail(7, 'cmr10', 43), {'glyphs': 26})
        self.assertEqual(kind, 'bin')
        self.assertEqual(src[:e], '4\\sqrt {1-\\xi ^2}+')
        # inner operators (braces, \\left..\\right) are not break points
        self.assertIsNone(tb.choose_split('f_{a=b}', self.tail(4, 'cmr10', 61), {'glyphs': 1}))
        self.assertIsNone(tb.choose_split('\\left(a=b\\right)', self.tail(3, 'cmr10', 61), {'glyphs': 2}))
        # several candidates: the glyph count decides
        self.assertEqual(tb.choose_split('a=b=c', self.tail(2, 'cmr10', 61), {'glyphs': 3})[1:], (1, 2))
        # two equally plausible candidates: not confident
        self.assertIsNone(tb.choose_split('a=b=c=d', self.tail(3, 'cmr10', 61), {'glyphs': 1}))
        # a unary minus is no break point
        self.assertEqual(tb.choose_split('-a-b', self.tail(3, 'cmsy10', 0), {'glyphs': 1})[1:], (2, 3))
        # Unicode math fonts name the operator by code point
        self.assertEqual(tb.operator_for({'font': '[latinmodern-math.otf]', 'char': 0x2264})[0], 'rel')

    def test_unsure_or_long_formula_reflows(self):
        # glyph counts that fit neither '=' better than the other
        body = '<p class="noindent">Here \\(a=b=c\\) and \\(x\\) end.</p>'
        paras = [para(line('Here ⟨m⟩', math_split=True, math_tail=self.tail(3, 'cmr10', 61)),
                      line('and ⟨m⟩ end.', starts_in_math=True, math_head={'glyphs': 2, 'space': True}))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['paragraphs'], 0)
        self.assertEqual(stats['skipped'], {'line break inside inline math': 1})
        # a formula over three lines
        body = '<p class="noindent">Here \\(a=b=c\\) end.</p>'
        paras = [para(line('Here ⟨m⟩', math_split=True, math_tail=self.tail(2, 'cmr10', 61)),
                      line('', math_split=True),
                      line('end.', starts_in_math=True, math_head={'glyphs': 1, 'space': True}))]
        out, stats, _ = tb.apply(body, paras)
        self.assertEqual(stats['skipped'], {'line break inside inline math': 1})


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

    def test_capture_list_label_quotation_indent_and_math_break(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            words = ' '.join(['word'] * 40)
            (root / 'main.tex').write_text(
                '\\documentclass{article}\\usepackage{fontspec}\\begin{document}\n'
                f'\\begin{{enumerate}}\\item {words}\n\\end{{enumerate}}\n'
                f'\\begin{{quotation}}{words}\\end{{quotation}}\n'
                f'{{\\relpenalty=-10000 Then $a+b=c+d$ {words}\\par}}\n\\end{{document}}\n')
            build = root / 'build'
            build.mkdir()
            subprocess.run(['lualatex', '-interaction=nonstopmode', '-output-directory=build', 'main.tex'],
                           cwd=root, capture_output=True, check=True)
            paras, check = tb.capture(root, 'main.tex', build)
            self.assertTrue(check['compared'] and check['identical'], check)
            main = [p for p in paras if p['group'] in tb.MAIN_GROUPS]
            item, quote, broken = main[0]['lines'], main[1]['lines'], main[2]['lines']
            self.assertEqual(item[0]['label']['text'], '1.')
            self.assertGreater(item[0]['label']['sep'], 0)
            self.assertTrue(item[0]['text'].startswith('word'))
            self.assertGreater(item[0]['shift'], 0)
            self.assertIsNone(quote[0]['label'])
            self.assertGreater(quote[0]['indent'], 0)         # \\itemindent of quotation
            self.assertTrue(broken[0]['math_split'])
            self.assertEqual(broken[0]['math_tail']['char'], 61)
            self.assertEqual(broken[0]['math_tail']['glyphs'], 4)
            self.assertTrue(broken[1]['starts_in_math'])
            self.assertEqual(broken[1]['math_head'], {'glyphs': 3, 'space': True})


if __name__ == '__main__':
    unittest.main()
