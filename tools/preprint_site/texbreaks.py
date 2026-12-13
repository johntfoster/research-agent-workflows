"""Reproduce the PDF's line breaks in the HTML preprint.

capture() re-runs the paper's own LuaLaTeX source with texbreaks.lua, which
records every line TeX sets, and checks that the run's text equals the
published PDF's. apply() aligns those lines with the words of the rendered
HTML and wraps each line of a body paragraph, list item, abstract paragraph or
float caption in <span class="tl">. The site stylesheet shows the spans as
justified lines in the PDF's font and measure when the window is wide enough,
and as ordinary inline text otherwise.

A paragraph receives line spans only when every one of its words is matched
and every line end falls on a word boundary, a recorded hyphenation, or an
identified operator inside an inline formula (which is then split in two);
otherwise it is left to reflow, and the count is reported.
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

MATH = "⟨m⟩"
MAIN_GROUPS = {"", "math_shift"}     # main text; math_shift = the part before a display
LUA = Path(__file__).with_name("texbreaks.lua")
SP_PER_BP = 65536 * 72.27 / 72          # CSS pt = PostScript point
ELIGIBLE = {"indent", "noindent", "cont"}
DASHES = "-\u2010\u2011\u2012\u2013\u2014"
VOID = {"br", "img", "hr", "meta", "input", "wbr", "col", "area", "base", "link", "source"}
TAG = re.compile(r"<!--.*?-->|<(/?)([a-zA-Z][\w-]*)([^>]*)>", re.S)
ENTITY = re.compile(r"&(#[xX][0-9a-fA-F]+|#\d+|\w+);")


# ---------------------------------------------------------------- capture

def capture(root: Path, main_tex: str, build_dir: Path, engine: str = "lualatex") -> tuple[list, dict]:
    """Typeset the paper again with the line recorder; return paragraphs and a check."""
    main = Path(main_tex).stem
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for src in build_dir.rglob("*"):
            if src.is_file() and src.suffix in {".aux", ".bbl", ".toc", ".out", ".lof", ".lot"}:
                dest = work / src.relative_to(build_dir)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
        out = work / "breaks.jsonl"
        lua = str(LUA).replace("\\", "/")
        cmd = [engine, "-interaction=nonstopmode", f"-output-directory={work}", f"-jobname={main}",
               f"\\directlua{{dofile([[{lua}]])}}\\input{{{main_tex}}}"]
        run = subprocess.run(cmd, cwd=root, env={**os.environ, "TEXBREAKS_OUT": str(out)},
                             capture_output=True, text=True)
        if not out.exists():
            raise RuntimeError(f"line-break capture failed:\n{run.stdout[-3000:]}")
        paragraphs = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
        check = compare_pdfs(work / f"{main}.pdf", build_dir / f"{main}.pdf")
    return paragraphs, check


def pdf_text(pdf: Path) -> list[str]:
    try:
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
    except OSError:
        return []
    return [line.rstrip() for line in text.splitlines()]


def compare_pdfs(new: Path, published: Path) -> dict:
    """Line-by-line text comparison of the capture run and the published PDF."""
    a, b = pdf_text(new), pdf_text(published)
    if not a or not b:
        return {"compared": False}
    differing = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
    return {"compared": True, "identical": differing == 0, "differing_lines": differing,
            "lines": len(b)}


# ---------------------------------------------------------------- matching keys

def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("---", "—").replace("--", "–")
    for a, b in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
                 ("``", '"'), ("''", '"')):
        text = text.replace(a, b)
    return text


def key_chars(token: str) -> str:
    """The characters that identify a word: letters, digits and a math marker."""
    t = normalize(token).replace(MATH, "\x00")
    return "".join(c for c in t.lower() if c.isalnum() or c == "\x00")


def word_key(token: str) -> str:
    return key_chars(token) or normalize(token)


# ---------------------------------------------------------------- HTML side

def html_paragraphs(body: str) -> list[dict]:
    """Text blocks of the body with their characters, source offsets and open tags.

    A block is a top-level body paragraph (kind "body"), a paragraph of a list
    item ("item") or of the abstract ("abstract"), or a float caption ("caption").
    """
    paragraphs, stack, pos = [], [], 0
    current = None
    inner: list[tuple[str, str]] = []
    for m in TAG.finditer(body):
        if current is not None and m.start() > pos:
            add_text(current, body, pos, m.start(), tuple(inner))
        pos = m.end()
        if m.group(0).startswith("<!--"):
            continue
        closing, name, attrs = m.group(1), m.group(2).lower(), m.group(3)
        self_closing = attrs.rstrip().endswith("/") or name in VOID
        if current is not None:
            if closing and name == current["name"] and not inner:
                current["end"] = m.start()
                paragraphs.append(current)
                current = None
            elif closing:
                if inner and inner[-1][0] == name:
                    inner.pop()
            elif not self_closing:
                inner.append((name, m.group(0)))
            continue
        if closing:
            names = [n for n, _ in stack]
            if names and names[-1] == name:
                stack.pop()
            elif name in names:
                while stack and stack.pop()[0] != name:
                    pass
            continue
        cls = re.search(r'class="([^"]*)"', attrs)
        classes = set(cls.group(1).split()) if cls else set()
        kind = block_kind(name, classes, stack)
        if kind:
            current = {"tag_start": m.start(), "tag_end": m.end(), "tag": m.group(0),
                       "name": name, "kind": kind, "chars": []}
            inner = []
        elif not self_closing:
            stack.append((name, classes))
    return paragraphs


def block_kind(name: str, classes: set, stack: list) -> str | None:
    if name == "div" and "caption" in classes:
        return "caption"
    if name != "p":
        return None
    if not stack:
        return "body" if classes & ELIGIBLE else None
    parent, pclasses = stack[-1]
    if parent == "li" and len(stack) >= 2 and stack[-2][0] in ("ol", "ul") and \
            all(n in ("ol", "ul", "li") for n, _ in stack):
        return "item"
    if parent == "div" and "abstract" in pclasses and len(stack) == 1:
        return "abstract"
    return None


def add_text(par: dict, body: str, start: int, end: int, stack: tuple) -> None:
    k = start
    while k < end:
        m = ENTITY.match(body, k, end)
        if m:
            for ch in html.unescape(m.group(0)):
                par["chars"].append((ch, k, m.end(), stack))
            k = m.end()
        else:
            par["chars"].append((body[k], k, k + 1, stack))
            k += 1


def html_words(par: dict) -> list[dict]:
    """Whitespace-separated words; inline math \\( ... \\) counts as one character."""
    chars, words, cur, in_math, i = par["chars"], [], None, False, 0
    n = len(chars)

    def start(idx):
        return {"text": "", "first": idx, "last": idx, "keypos": [], "maths": []}

    while i < n:
        c = chars[i][0]
        if not in_math and c == "\\" and i + 1 < n and chars[i + 1][0] == "(":
            cur = cur or start(i)
            cur["maths"].append([i, None])
            in_math, i = True, i + 2
            continue
        if in_math:
            if c == "\\" and i + 1 < n and chars[i + 1][0] == ")":
                in_math = False
                cur["text"] += MATH
                cur["keypos"].append(i + 1)
                cur["maths"][-1][1] = i + 1
                cur["last"] = i + 1
                i += 2
            else:
                i += 1
            continue
        if c.isspace():
            if cur:
                words.append(cur)
                cur = None
            i += 1
            continue
        cur = cur or start(i)
        cur["text"] += c
        cur["last"] = i
        for kc in key_chars(c):
            cur["keypos"].append(i)
        i += 1
    if cur:
        words.append(cur)
    return words


# ---------------------------------------------------------------- alignment

def tex_tokens(paragraphs: list[dict]) -> tuple[list[dict], list[dict]]:
    """Tokens of the main-text paragraphs, and per paragraph its line ends.

    Each line end is (last token, split): split is None at a word boundary, the
    number of key characters before a hyphenation point, or ("math", k, tail,
    head) when the line ends inside the k-th formula (0-based) of the token.
    """
    tokens, paras = [], []
    for p in paragraphs:
        if p.get("group", "") not in MAIN_GROUPS:
            continue
        first = len(tokens)
        ends, carry = [], None
        lines = p["lines"]
        for li, line in enumerate(lines):
            words = line["text"].split(" ") if line["text"] else []
            nxt = lines[li + 1] if li + 1 < len(lines) else None
            if carry is not None and words:
                head = words.pop(0)
                tokens[carry]["text"] += head
            for w in words:
                tokens.append({"text": w})
            end = len(tokens) - 1
            if line.get("hyphen") and nxt and tokens and end >= first:
                stem = tokens[end]["text"]
                if stem.endswith("-"):
                    stem = stem[:-1]          # dashes are not key characters; the HTML
                                              # word decides whether the hyphen was added
                ends.append((end, len(key_chars(stem))))
                tokens[end]["text"] = stem
                carry = end
            elif nxt and (line.get("math_split") or nxt.get("starts_in_math")) and tokens \
                    and end >= first:
                # k = -1: the line does not end in a formula after all; leave to reflow
                k = tokens[end]["text"].count(MATH) - 1 if tokens[end]["text"].endswith(MATH) else -1
                head = nxt.get("math_head") or {}
                ends.append((end, ("math", k, line.get("math_tail"), head)))
                # Without a space after the formula, the next line's first word
                # (e.g. punctuation) belongs to the same token.
                carry = None if head.get("space", True) else end
            else:
                ends.append((end, None))
                carry = None
        paras.append({"first": first, "last": len(tokens) - 1, "ends": ends, "lines": lines})
    return tokens, paras


def apply(body: str, paragraphs: list[dict]) -> tuple[str, dict, dict]:
    """Wrap matched paragraph lines in spans. Returns (body, stats, typography)."""
    main_lines = [ln for p in paragraphs if p.get("group", "") in MAIN_GROUPS for ln in p["lines"]]
    if not main_lines:
        return body, {"paragraphs": 0}, {}
    full_width = max(ln["width"] for ln in main_lines if ln["shift"] == 0)
    body_size = Counter(ln["size"] for ln in main_lines if ln["size"]).most_common(1)[0][0]
    typo = {
        "textwidth_pt": round(full_width / SP_PER_BP, 3),
        "font_size_pt": round(body_size / SP_PER_BP, 3),
        "baselineskip_pt": round(Counter(ln["baselineskip"] for ln in main_lines
                                         if ln["size"] == body_size).most_common(1)[0][0] / SP_PER_BP, 3),
        "parindent_pt": round(max((ln["indent"] for ln in main_lines), default=0) / SP_PER_BP, 3),
    }

    body_lh = Counter(ln["baselineskip"] for ln in main_lines
                      if ln["size"] == body_size).most_common(1)[0][0]

    hpars = html_paragraphs(body)
    hwords = []
    for pi, par in enumerate(hpars):
        for w in html_words(par):
            w["par"] = pi
            hwords.append(w)
    tokens, tpars = tex_tokens(paragraphs)
    matcher = difflib.SequenceMatcher(None, [word_key(t["text"]) for t in tokens],
                                      [word_key(w["text"]) for w in hwords], autojunk=False)
    t2h = {}
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            t2h[a + k] = b + k

    edits: list[tuple[int, int, str]] = []
    done, skipped = set(), Counter()
    set_count, line_count = Counter(), Counter()
    for tp in tpars:
        lines = tp["lines"]
        if tp["last"] < tp["first"]:
            continue
        mapped = [t2h.get(t) for t in range(tp["first"], tp["last"] + 1)]
        if sum(m is not None for m in mapped) * 2 < len(mapped):
            skipped["not in an HTML text block (heading, title, table, bibliography)"] += 1
            continue
        if len({(ln["width"], ln["shift"]) for ln in lines}) > 1:
            skipped["measure varies within the paragraph"] += 1
            continue
        if None in mapped or mapped != list(range(mapped[0], mapped[0] + len(mapped))):
            skipped["words not matched"] += 1
            continue
        pi = hwords[mapped[0]]["par"]
        par = hpars[pi]
        pwords = [w for w in hwords if w["par"] == pi]
        if pi in done or hwords[mapped[0]] is not pwords[0] or hwords[mapped[-1]] is not pwords[-1]:
            skipped["paragraph boundaries differ"] += 1
            continue
        ends = [e for e, _ in tp["ends"][:-1]]
        if ends != sorted(set(ends)):
            skipped["line break inside inline math"] += 1     # a formula over three lines
            continue
        breaks, reason = [], None
        for end, split in tp["ends"][:-1]:
            w = hwords[t2h[end]]
            if isinstance(split, tuple):
                brk = math_break_point(par, w, split)
                reason = "line break inside inline math"
            else:
                brk = break_point(par, w, split)
                reason = "hyphenation point not in the HTML word"
            if brk is None:
                break
            breaks.append(brk)
        else:
            done.add(pi)
            set_count[par["kind"]] += 1
            line_count[par["kind"]] += len(lines)
            measure = None
            ln0 = lines[0]
            size = Counter(ln["size"] for ln in lines if ln["size"]).most_common(1)
            size = size[0][0] if size else body_size
            if par["kind"] != "body" or ln0["width"] != full_width or ln0["shift"] != 0 \
                    or size != body_size:
                measure = {"w": ln0["width"], "x": ln0["shift"], "size": size,
                           "lh": ln0["baselineskip"] or body_lh}
                if par["kind"] == "item" and ln0.get("label"):
                    measure["label"] = ln0["label"]
            edits.extend(paragraph_edits(par, breaks, ln0["indent"], measure))
            continue
        skipped[reason] += 1

    for start, end, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        body = body[:start] + text + body[end:]
    kinds = Counter(p["kind"] for p in hpars)
    stats = {"paragraphs": set_count["body"], "lines": line_count["body"],
             "body_paragraphs_in_html": kinds["body"],
             "other_blocks": {k: {"set": set_count[k], "lines": line_count[k], "in_html": kinds[k]}
                              for k in sorted(kinds) if k != "body"},
             "skipped": dict(skipped)}
    return body, stats, typo


def break_point(par: dict, word: dict, split):
    """Where the line ends after `word`: {offset, stack, hyphen}."""
    chars = par["chars"]
    if split is None:
        nxt = word["last"] + 1
        if nxt < len(chars) and chars[nxt][0].isspace():
            return {"offset": chars[nxt][1], "stack": chars[nxt][3]}
        return {"offset": chars[word["last"]][2], "stack": chars[word["last"]][3]}
    if split <= 0 or split > len(word["keypos"]) - 1:
        return None
    c = word["keypos"][split - 1]
    nxt = word["keypos"][split]
    hyphen_in_html = any(chars[k][0] in DASHES for k in range(c + 1, nxt))
    if hyphen_in_html:
        k = max(k for k in range(c + 1, nxt) if chars[k][0] in DASHES)
        return {"offset": chars[k][2], "stack": chars[k][3]}
    return {"offset": chars[c][2], "stack": chars[c][3], "hyphen": True}


# ---------------------------------------------------------------- breaks inside inline math

# TeX breaks a formula only after a relation or binary operator at its outer
# level. The last glyph of the line (font, char) names that operator; these are
# the source spellings that end in it. Legacy (OT1/OMS/OML) fonts by name
# prefix; Unicode math fonts use the code point itself.
_REL, _BIN = "rel", "bin"
LEGACY_OPS = {
    ("cmr", 61): (_REL, ["=", "\\ne", "\\neq"]), ("cmr", 43): (_BIN, ["+"]),
    ("cmr", 58): (_REL, [":"]),
    ("cmmi", 60): (_REL, ["<"]), ("cmmi", 62): (_REL, [">"]),
    ("cmsy", 0): (_BIN, ["-"]), ("cmsy", 1): (_BIN, ["\\cdot"]), ("cmsy", 2): (_BIN, ["\\times"]),
    ("cmsy", 3): (_BIN, ["\\ast", "*"]), ("cmsy", 6): (_BIN, ["\\pm"]),
    ("cmsy", 7): (_BIN, ["\\mp"]), ("cmsy", 14): (_BIN, ["\\circ"]),
    ("cmsy", 20): (_REL, ["\\le", "\\leq"]), ("cmsy", 21): (_REL, ["\\ge", "\\geq"]),
    ("cmsy", 17): (_REL, ["\\equiv"]), ("cmsy", 24): (_REL, ["\\sim"]),
    ("cmsy", 25): (_REL, ["\\approx"]), ("cmsy", 33): (_REL, ["\\to", "\\rightarrow", "\\mapsto"]),
    ("cmsy", 41): (_REL, ["\\Rightarrow", "\\implies"]), ("cmsy", 50): (_REL, ["\\in"]),
    ("cmsy", 26): (_REL, ["\\subset"]), ("cmsy", 18): (_REL, ["\\subseteq"]),
    ("cmsy", 39): (_REL, ["\\simeq"]), ("cmsy", 47): (_REL, ["\\propto"]),
}
UNICODE_OPS = {
    "=": (_REL, ["=", "\\ne", "\\neq"]), "+": (_BIN, ["+"]), "\u2212": (_BIN, ["-"]),
    "<": (_REL, ["<"]), ">": (_REL, [">"]), "\u2264": (_REL, ["\\le", "\\leq"]),
    "\u2265": (_REL, ["\\ge", "\\geq"]), "\u2248": (_REL, ["\\approx"]),
    "\u223c": (_REL, ["\\sim"]), "\u2261": (_REL, ["\\equiv"]),
    "\u2192": (_REL, ["\\to", "\\rightarrow"]), "\u00d7": (_BIN, ["\\times"]),
    "\u22c5": (_BIN, ["\\cdot"]), "\u00b1": (_BIN, ["\\pm"]), "\u2208": (_REL, ["\\in"]),
}
# Commands that typeset no glyph of their own, or several.
NO_GLYPH = {"frac", "tfrac", "dfrac", "mathbf", "mathrm", "mathit", "mathsf", "mathcal",
            "mathbb", "boldsymbol", "bm", "text", "textrm", "mathrm", "operatorname",
            "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
            "quad", "qquad", "displaystyle", "textstyle", "limits", "nolimits", "mathop",
            "mathrel", "mathbin", "mathord", "mathopen", "mathclose", "phantom", "hphantom",
            "vphantom", "mathstrut", "strut", "kern", "mkern", "hspace", "mskip", "underbrace",
            "overbrace", "overline", "underline", "begin", "end"}
MULTI_GLYPH = {"ln", "log", "exp", "sin", "cos", "tan", "sinh", "cosh", "tanh", "max", "min",
               "sup", "inf", "det", "lim", "arg", "deg", "dim", "ker", "sec", "csc", "cot",
               "arcsin", "arccos", "arctan", "Pr", "gcd", "hom", "liminf", "limsup", "tr", "div"}
STYLE_SWITCH = {"displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle", "rm", "bf",
                "it", "cal", "sf", "tt", "color", "boldmath", "mit"}


def operator_for(tail: dict):
    """(kind, source spellings) of the operator that ends a broken formula's line."""
    font, char = tail.get("font", ""), tail.get("char", -1)
    m = re.match(r"\[?([A-Za-z]+?)\d*(?:-|\]|$)", font)
    family = m.group(1).lower() if m else ""
    for (fam, code), op in LEGACY_OPS.items():
        if family == fam and char == code:
            return op
    return UNICODE_OPS.get(chr(char)) if char >= 0 else None


def math_operators(src: str, spellings: list, kind: str):
    """Outer-level occurrences of the operator in a formula's TeX source.

    Returns ([(start, end, glyphs up to and including the operator)], estimated
    glyphs of the whole formula), or None when the source has a style switch at
    the outer level that a split would lose.
    """
    out, depth, lr, glyphs, i, n = [], 0, 0, 0, 0, len(src)
    prev = None                                   # previous significant atom: None, "op", "open", "ord"
    while i < n:
        c = src[i]
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", src[i:])
            name = m.group(1)
            j = i + len(m.group(0))
            spelled = "\\" + name
            if name == "left":
                lr += 1
            elif name == "right":
                lr -= 1
            elif depth == 0 and lr == 0 and name in STYLE_SWITCH:
                return None
            if name in MULTI_GLYPH:
                glyphs += len(name)
            elif name.isalpha() and name not in NO_GLYPH:
                glyphs += 1
            elif not name.isalpha() and name in "{}|%&$#_":
                glyphs += 1
            if spelled in spellings and depth == 0 and lr == 0 and \
                    not (j < n and src[j].isalpha()) and (kind == _REL or prev == "ord"):
                out.append((i, j, glyphs))
            if name in ("left",):
                prev = "open"
            elif spelled in spellings or name in ("cdot", "times", "le", "ge", "leq", "geq", "pm"):
                prev = "op"
            elif name.isalpha() and name not in NO_GLYPH:
                prev = "ord"
            i = j
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            prev = "ord"
        elif c.isspace() or c in "^_&~":
            pass
        else:
            glyphs += 1
            if c in spellings and depth == 0 and lr == 0 and (kind == _REL or prev == "ord"):
                out.append((i, i + 1, glyphs))
            if c in "=<>+-*:":
                prev = "op"
            elif c in "([":
                prev = "open"
            else:
                prev = "ord"
        i += 1
    return out, glyphs


def choose_split(src: str, tail: dict, head: dict):
    """Where TeX broke this formula: (kind, start, end) in src, or None if unsure."""
    if not tail:
        return None
    op = operator_for(tail)
    if op is None:
        return None
    kind, spellings = op
    found = math_operators(src, spellings, kind)
    if not found or not found[0]:
        return None
    cands, total_est = found
    if len(cands) == 1:
        return kind, cands[0][0], cands[0][1]
    t = tail.get("glyphs", 0)
    total = t + (head.get("glyphs") or 0)
    scale = total_est / total if total else 1.0
    errs = sorted((abs(g - t * scale), s, e) for s, e, g in cands)
    best, second = errs[0][0], errs[1][0]
    if best <= max(1.0, 0.15 * t * scale) and second >= 2 * best + 2:
        return kind, errs[0][1], errs[0][2]
    return None


def math_break_point(par: dict, word: dict, split: tuple):
    """Break inside the k-th formula of `word` after TeX's operator."""
    _, k, tail, head = split
    if not 0 <= k < len(word["maths"]) or word["maths"][k][1] is None:
        return None
    chars = par["chars"]
    o, c = word["maths"][k]
    seg = chars[o + 2:c - 1]                     # between \( and \)
    if len({ch[3] for ch in seg}) > 1:
        return None                              # markup inside the formula
    src = "".join(ch[0] for ch in seg)
    found = choose_split(src, tail, head)
    if found is None:
        return None
    kind, s, e = found
    first, last = seg[s], seg[e - 1]
    pre = "\\:" if kind == _BIN else ""        # keep the binary operator's space before it
    gap = "thick" if kind == _REL else "med"
    return {"offset": last[2], "stack": last[3], "before": f"\\)<span class=\"msp {gap}\"></span>",
            "after": "\\(", "insert": [(first[1], pre)] if pre else []}


def strip_id(tag: str) -> str:
    return re.sub(r'\s(?:id|name)="[^"]*"', "", tag)


def paragraph_edits(par: dict, breaks: list, indent_sp: int, measure: dict | None = None
                    ) -> list[tuple[int, int, str]]:
    edits = []
    tag = par["tag"]
    extra = " tl-measure" if measure else ""
    tag = re.sub(r'class="([^"]*)"', lambda m: f'class="{m.group(1)} tex-lines{extra}"', tag, count=1)
    if measure:
        pt = lambda sp: f"{sp / SP_PER_BP:.3f}pt"
        style = (f"--tl-w:{pt(measure['w'])};--tl-x:{pt(measure['x'])};"
                 f"--tl-size:{pt(measure['size'])};--tl-lh:{pt(measure['lh'])}")
        label = measure.get("label")
        if isinstance(label, str):
            label = {"text": label}
        if label:
            style += f";--tl-sep:{pt(label.get('sep', 0))}"
            style += f'" data-tl-label="{html.escape(label.get("text", ""))}'
        tag = re.sub(r"\s*>$", f' style="{style}">', tag)
    style = f' style="text-indent:{indent_sp / SP_PER_BP:.3f}pt"' if indent_sp else ""
    first_cls = "tl last" if not breaks else "tl"
    edits.append((par["tag_start"], par["tag_end"], f'{tag}<span class="{first_cls}"{style}>'))
    for n, brk in enumerate(breaks):
        stack = brk["stack"]
        cls = "tl last" if n == len(breaks) - 1 else "tl"
        closers = "".join(f"</{name}>" for name, _ in reversed(stack))
        openers = "".join(strip_id(t) for _, t in stack)
        mark = ('<span class="hy">-</span>' if brk.get("hyphen") else "") + brk.get("before", "") + \
            closers + f'</span><span class="{cls}">' + openers + brk.get("after", "")
        edits.append((brk["offset"], brk["offset"], mark))
        for offset, text in brk.get("insert", []):
            edits.append((offset, offset, text))
    edits.append((par["end"], par["end"], "</span>"))
    return edits
