"""Reproduce the PDF's line breaks in the HTML preprint.

capture() re-runs the paper's own LuaLaTeX source with texbreaks.lua, which
records every line TeX sets, and checks that the run's text equals the
published PDF's. apply() aligns those lines with the words of the rendered
HTML and wraps each line of a body paragraph in <span class="tl">. The site
stylesheet shows the spans as justified lines in the PDF's font and measure
when the window is wide enough, and as ordinary inline text otherwise.

A paragraph receives line spans only when every one of its words is matched
and every line end falls on a word boundary (or a recorded hyphenation);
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
    """Top-level body paragraphs with their characters, source offsets and open tags."""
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
            if closing and name == "p" and not inner:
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
            if stack and stack[-1] == name:
                stack.pop()
            elif name in stack:
                while stack and stack.pop() != name:
                    pass
        elif name == "p" and not stack:
            cls = re.search(r'class="([^"]*)"', attrs)
            if cls and set(cls.group(1).split()) & ELIGIBLE:
                current = {"tag_start": m.start(), "tag_end": m.end(), "tag": m.group(0),
                           "chars": []}
                inner = []
            else:
                stack.append(name)
        elif not self_closing:
            stack.append(name)
    return paragraphs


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
        return {"text": "", "first": idx, "last": idx, "keypos": []}

    while i < n:
        c = chars[i][0]
        if not in_math and c == "\\" and i + 1 < n and chars[i + 1][0] == "(":
            cur = cur or start(i)
            in_math, i = True, i + 2
            continue
        if in_math:
            if c == "\\" and i + 1 < n and chars[i + 1][0] == ")":
                in_math = False
                cur["text"] += MATH
                cur["keypos"].append(i + 1)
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
    """Tokens of the main-text paragraphs, and per paragraph its line ends."""
    tokens, paras = [], []
    for p in paragraphs:
        if p.get("group", "") not in MAIN_GROUPS:
            continue
        first = len(tokens)
        ends, carry = [], None
        lines = p["lines"]
        for li, line in enumerate(lines):
            words = line["text"].split(" ") if line["text"] else []
            if carry is not None and words:
                head = words.pop(0)
                tokens[carry]["text"] += head
            for w in words:
                tokens.append({"text": w})
            end = len(tokens) - 1
            if line.get("hyphen") and li + 1 < len(lines) and tokens and end >= first:
                stem = tokens[end]["text"]
                if stem.endswith("-"):
                    stem = stem[:-1]          # dashes are not key characters; the HTML
                                              # word decides whether the hyphen was added
                ends.append((end, len(key_chars(stem))))
                tokens[end]["text"] = stem
                carry = end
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
    done, skipped, lines_set = set(), Counter(), 0
    for tp in tpars:
        lines = tp["lines"]
        if tp["last"] < tp["first"]:
            continue
        if any(ln["width"] != full_width or ln["shift"] != 0 or ln["size"] not in (body_size, 0)
               for ln in lines):
            skipped["not body text"] += 1
            continue
        if any(ln.get("math_split") or nxt.get("starts_in_math")
               for ln, nxt in zip(lines[:-1], lines[1:])):
            skipped["line break inside inline math"] += 1
            continue
        mapped = [t2h.get(t) for t in range(tp["first"], tp["last"] + 1)]
        if None in mapped or mapped != list(range(mapped[0], mapped[0] + len(mapped))):
            skipped["words not matched"] += 1
            continue
        pi = hwords[mapped[0]]["par"]
        par = hpars[pi]
        pwords = [w for w in hwords if w["par"] == pi]
        if pi in done or hwords[mapped[0]] is not pwords[0] or hwords[mapped[-1]] is not pwords[-1]:
            skipped["paragraph boundaries differ"] += 1
            continue
        breaks = []
        for end, split in tp["ends"][:-1]:
            w = hwords[t2h[end]]
            brk = break_point(par, w, split)
            if brk is None:
                break
            breaks.append(brk)
        else:
            done.add(pi)
            lines_set += len(lines)
            edits.extend(paragraph_edits(par, breaks, lines[0]["indent"]))
            continue
        skipped["hyphenation point not in the HTML word"] += 1

    for start, end, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        body = body[:start] + text + body[end:]
    stats = {"paragraphs": len(done), "lines": lines_set,
             "body_paragraphs_in_html": len(hpars), "skipped": dict(skipped)}
    return body, stats, typo


def break_point(par: dict, word: dict, split):
    """(offset, open tags, add hyphen) where the line ends after `word`."""
    chars = par["chars"]
    if split is None:
        nxt = word["last"] + 1
        if nxt < len(chars) and chars[nxt][0].isspace():
            return chars[nxt][1], chars[nxt][3], False
        return chars[word["last"]][2], chars[word["last"]][3], False
    if split <= 0 or split > len(word["keypos"]) - 1:
        return None
    c = word["keypos"][split - 1]
    nxt = word["keypos"][split]
    hyphen_in_html = any(chars[k][0] in DASHES for k in range(c + 1, nxt))
    if hyphen_in_html:
        k = max(k for k in range(c + 1, nxt) if chars[k][0] in DASHES)
        return chars[k][2], chars[k][3], False
    return chars[c][2], chars[c][3], True


def strip_id(tag: str) -> str:
    return re.sub(r'\s(?:id|name)="[^"]*"', "", tag)


def paragraph_edits(par: dict, breaks: list, indent_sp: int) -> list[tuple[int, int, str]]:
    edits = []
    tag = par["tag"]
    tag = re.sub(r'class="([^"]*)"', lambda m: f'class="{m.group(1)} tex-lines"', tag, count=1)
    style = f' style="text-indent:{indent_sp / SP_PER_BP:.3f}pt"' if indent_sp else ""
    first_cls = "tl last" if not breaks else "tl"
    edits.append((par["tag_start"], par["tag_end"], f'{tag}<span class="{first_cls}"{style}>'))
    for n, (offset, stack, hyphen) in enumerate(breaks):
        cls = "tl last" if n == len(breaks) - 1 else "tl"
        closers = "".join(f"</{name}>" for name, _ in reversed(stack))
        openers = "".join(strip_id(t) for _, t in stack)
        mark = ('<span class="hy">-</span>' if hyphen else "") + closers + \
            f'</span><span class="{cls}">' + openers
        edits.append((offset, offset, mark))
    edits.append((par["end"], par["end"], "</span>"))
    return edits
