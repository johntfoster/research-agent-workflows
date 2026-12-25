#!/usr/bin/env python3
"""Marked review copy: the manuscript with the changes since a baseline Git ref.

    python3 .agent/shared/tools/preprint_site/review_diff.py --baseline <ref> --output DIR

Steps (every file is written under the preview directory; the paper is never touched):
  1. flatten  the baseline (read with `git show <ref>:path`, never checked out) and the
              working tree into one TeX file each, following \\input/\\include and the
              paper's input_macros (site.json) as latexpand does; the macros file stays
              an \\input so both sides share it
  2. diff     latexdiff -t CFONT --math-markup=whole --disable-citation-markup, \\label
              kept out of the safe commands; on failure, coarser tiers (math-markup
              coarse, then off, then a paragraph-level diff written here) so a page is
              always produced. A deleted/added display pair holding the same formula
              collapses to the current display; when it only gained numbers it sits
              between \\DIFnumbegin{rows} and \\DIFnumend, which mark those numbers alone
  3. shadow   a shadow paper root (DIR/root) whose main file inputs the diff body, so
              render_manuscript.py renders it through the same tex4ht pipeline. \\DIFadd,
              \\DIFdel and the DIF*begin/end markers become <span class="diffadd|diffdel">
              and empty marker spans; preview.js colours whole changed blocks between
              markers (math included)
  4. pdf      optional (--pdf): typeset the marked copy for download as diff.pdf, in the
              preview's style (PDF_DIF: blue underline, red strike-through)

Ask in the marked view never points at the diff: the server locates questions in the
clean sources (watch.py), and the page drops deleted text from the selection.
Standard library only, plus latexdiff and the TeX tools the renderer already needs.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from siteconfig import CONFIG, ROOT, SITE, TOOLS, expand_input_macros  # noqa: E402

MACROS = Path(CONFIG["macros_tex"]).with_suffix("").as_posix() if CONFIG.get("macros_tex") else ""
INPUT = re.compile(r"\\(input|include)\{([^}]+)\}")

# HTML meaning of latexdiff's commands, for tex4ht (after the diff preamble, so they win).
HTML_DIF = r"""
\makeatletter
\providecommand{\DIFadd}[1]{}\providecommand{\DIFdel}[1]{}
\renewcommand{\DIFadd}[1]{\HCode{<span class="diffadd">}#1\HCode{</span>}}
\renewcommand{\DIFdel}[1]{\HCode{<span class="diffdel">}#1\HCode{</span>}}
\providecommand{\DIFaddbegin}{}\providecommand{\DIFaddend}{}
\providecommand{\DIFdelbegin}{}\providecommand{\DIFdelend}{}
\renewcommand{\DIFaddbegin}{\HCode{<span class="difmark" data-dif="add-begin"></span>}}
\renewcommand{\DIFaddend}{\HCode{<span class="difmark" data-dif="add-end"></span>}}
\renewcommand{\DIFdelbegin}{\HCode{<span class="difmark" data-dif="del-begin"></span>}}
\renewcommand{\DIFdelend}{\HCode{<span class="difmark" data-dif="del-end"></span>}}
\providecommand{\DIFaddFL}[1]{}\providecommand{\DIFdelFL}[1]{}
\renewcommand{\DIFaddFL}[1]{\DIFadd{#1}}\renewcommand{\DIFdelFL}[1]{\DIFdel{#1}}
\providecommand{\DIFaddbeginFL}{}\providecommand{\DIFaddendFL}{}
\providecommand{\DIFdelbeginFL}{}\providecommand{\DIFdelendFL}{}
\renewcommand{\DIFaddbeginFL}{\DIFaddbegin}\renewcommand{\DIFaddendFL}{\DIFaddend}
\renewcommand{\DIFdelbeginFL}{\DIFdelbegin}\renewcommand{\DIFdelendFL}{\DIFdelend}
\providecommand{\DIFmodbegin}{}\providecommand{\DIFmodend}{}
\providecommand{\DIFaddtex}[1]{#1}\providecommand{\DIFdeltex}[1]{#1}
\providecommand{\DIFnumbegin}[1]{}\providecommand{\DIFnumend}{}\providecommand{\DIFnumrow}{}
\renewcommand{\DIFnumbegin}[1]{\HCode{<span class="difmark" data-dif="num-begin" data-rows="#1"></span>}}
\renewcommand{\DIFnumend}{\HCode{<span class="difmark" data-dif="num-end"></span>}}
\renewcommand{\DIFnumrow}{}
\makeatother
"""

# The marked PDF in the preview's style: added text blue and underlined, deleted text red and
# struck through, changed formulas coloured whole, and a display that only gained its number
# keeps its formula plain with the number alone marked as added (inserted before \begin{document}).
PDF_DIF = r"""
%DIF preview marking (review_diff.py)
\definecolor{DIFaddcolor}{rgb}{0.122,0.373,0.749}
\definecolor{DIFdelcolor}{rgb}{0.753,0.149,0.176}
\makeatletter
% lua-ul rules any content (citations, references, inline math) without parsing it; ulem
% cannot, so other engines get the colours alone.
\ifdefined\directlua\IfFileExists{lua-ul.sty}{\RequirePackage{lua-ul}}{}\fi
\ifdefined\underLine
  \let\DIF@under\underLine\let\DIF@strike\strikeThrough
\else
  \let\DIF@under\@firstofone\let\DIF@strike\@firstofone
\fi
\DeclareRobustCommand{\DIFaddtex}[1]{{\protect\color{DIFaddcolor}\ifmmode
  \expandafter\@firstoftwo\else\expandafter\@secondoftwo\fi{#1}{\DIF@under{#1}}}}
\DeclareRobustCommand{\DIFdeltex}[1]{{\protect\color{DIFdelcolor}\ifmmode
  \expandafter\@firstoftwo\else\expandafter\@secondoftwo\fi{#1}{\DIF@strike{#1}}}}
\providecommand{\DIFnumbegin}[1]{}\providecommand{\DIFnumend}{}\providecommand{\DIFnumrow}{}
\newif\ifDIF@numrow
\renewcommand{\DIFnumrow}{\global\DIF@numrowtrue}
\renewcommand{\DIFnumbegin}[1]{\begingroup\global\DIF@numrowfalse\let\DIF@tagform\tagform@
  \def\tagform@##1{\ifDIF@numrow\global\DIF@numrowfalse\maketag@@@{\color{DIFaddcolor}%
    \DIF@under{(\ignorespaces##1\unskip\@@italiccorr)}}\else\DIF@tagform{##1}\fi}}
\renewcommand{\DIFnumend}{\endgroup\global\DIF@numrowfalse\ignorespaces}
\makeatother
"""

# The same commands for MathJax, when latexdiff marks up inside a formula.
MATHJAX_DIF = {   # colour comes from the page (preview.css), which marks whole changed formulas
    "DIFadd": ["{#1}", 1], "DIFdel": ["{#1}", 1], "DIFaddFL": ["{#1}", 1], "DIFdelFL": ["{#1}", 1],
    "DIFaddbegin": "", "DIFaddend": "", "DIFdelbegin": "", "DIFdelend": "",
    "DIFaddbeginFL": "", "DIFaddendFL": "", "DIFdelbeginFL": "", "DIFdelendFL": "",
    "DIFmodbegin": "", "DIFmodend": "", "DIFnumbegin": ["", 1], "DIFnumend": "", "DIFnumrow": "",
}

TIERS = [
    ("latexdiff, whole-formula markup", ["--math-markup=whole"]),
    ("latexdiff, coarse markup", ["--math-markup=coarse"]),
    ("latexdiff, no math markup", ["--math-markup=off"]),
    ("paragraph diff", None),
]


# ---------------------------------------------------------------- flatten

def strip_comment(line: str) -> str:
    """Drop a TeX comment (an unescaped %) from one line, keeping its newline."""
    m = re.search(r"(?<!\\)%", line)
    if not m:
        return line
    nl = "\n" if line.endswith("\n") else ""
    keep = line[:m.start()]
    return (keep + nl) if keep.strip() else ("%\n" if nl else "%")


def flatten(read, main: str) -> str:
    """One TeX file from `main` and everything it inputs; `read(path)` gives a file or None."""
    def expand(text: str, depth: int = 0) -> str:
        text = expand_input_macros(text)
        text = "".join(strip_comment(l) for l in text.splitlines(keepends=True))

        def sub(m: re.Match) -> str:
            name = m.group(2)
            if name.endswith(".pgf") or "#" in name:
                return m.group(0)
            base = name[:-4] if name.endswith(".tex") else name
            if base == MACROS or depth > 20:
                return m.group(0)
            body = read(f"{base}.tex")
            if body is None:      # the other branch of an \IfFileExists, or a figure
                return m.group(0)
            return expand(body, depth + 1).rstrip("\n") + "\n"
        return INPUT.sub(sub, text)
    return expand(read(main) or "")


def reader_worktree(root: Path):
    def read(rel: str):
        p = root / rel
        return p.read_text(errors="replace") if p.is_file() else None
    return read


def reader_git(root: Path, ref: str):
    def read(rel: str):
        r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{rel}"],
                           capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    return read


def resolve_ref(root: Path, ref: str) -> str:
    if not ref or ref.startswith("-"):
        raise SystemExit(f"review_diff: baseline {ref!r} is not a commit in {root}")
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", f"{ref}^{{commit}}"],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"review_diff: baseline {ref!r} is not a commit in {root}")
    return r.stdout.strip()


# ---------------------------------------------------------------- diff

def latexdiff(old: Path, new: Path, extra: list[str]) -> str:
    cmd = ["latexdiff", "-t", "CFONT", "--disable-citation-markup", "--exclude-safecmd=label",
           "--append-context2cmd=abstract", "--allow-spaces", *extra, str(old), str(new)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode or "\\begin{document}" not in r.stdout:
        tail = (r.stderr or "").strip().splitlines()[-3:]
        raise RuntimeError("latexdiff failed: " + " / ".join(tail))
    return r.stdout


def split_doc(tex: str) -> tuple[str, str]:
    i = tex.find("\\begin{document}")
    j = tex.rfind("\\end{document}")
    if i < 0:
        return "", tex
    return tex[:i], tex[i + len("\\begin{document}"):j if j > i else len(tex)]


def paragraph_diff(old: str, new: str) -> str:
    """Coarsest markup: whole paragraphs added or deleted (always valid TeX)."""
    pre_new, body_new = split_doc(new)
    _, body_old = split_doc(old)
    a = re.split(r"\n\s*\n", body_old)
    b = re.split(r"\n\s*\n", body_new)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out += b[j1:j2]
            continue
        if tag in ("replace", "delete"):
            for p in a[i1:i2]:
                p = re.sub(r"\\label\{[^}]*\}", "", p)
                out.append("\\DIFdelbegin " + p + "\n\\DIFdelend ")
        if tag in ("replace", "insert"):
            for p in b[j1:j2]:
                out.append("\\DIFaddbegin " + p + "\n\\DIFaddend ")
    preamble = pre_new + "\n\\providecommand{\\DIFaddbegin}{}\\providecommand{\\DIFaddend}{}" \
        "\\providecommand{\\DIFdelbegin}{}\\providecommand{\\DIFdelend}{}\n"
    return preamble + "\\begin{document}" + "\n\n".join(out) + "\\end{document}\n"


def count_changes(body: str) -> dict:
    return {"added": len(re.findall(r"\\DIFaddbegin\b", body)),
            "deleted": len(re.findall(r"\\DIFdelbegin\b", body)),
            "numbered": len(re.findall(r"\\DIFnumbegin\b", body))}


# ---------------------------------------------------------------- displays that only gained a number
#
# latexdiff marks a display whose environment or label changed as a whole deletion plus a
# whole addition, so an unnumbered display that only gained its number appears twice, once
# red and once blue. When the two versions hold the same formula, keep only the current one:
# plain when the old version was numbered too (a label change is invisible), else between
# \DIFnumbegin and \DIFnumend, which mark its number alone as added.

DISPLAY_ENVS = r"equation|align|gather|multline|flalign|alignat|eqnarray|displaymath"
DISPLAY = re.compile(r"\\begin\{(" + DISPLAY_ENVS + r")(\*?)\}(.*?)\\end\{\1\2\}"
                     r"|(?<!\\)\\\[(.*?)(?<!\\)\\\]", re.S)       # \[ … \], not a row break \\[2pt]
NUMBER_PAIR = re.compile(r"\\DIFdelbegin\b(?P<old>(?:(?!\\DIFdel(?:begin|end)\b).)*)\\DIFdelend\b\s*"
                         r"\\DIFaddbegin\b(?P<new>(?:(?!\\DIFadd(?:begin|end)\b).)*)\\DIFaddend\b[ \t]*",
                         re.S)


def unwrap(tex: str, cmds: tuple[str, ...]) -> str:
    """Replace each \\cmd{arg} (cmd in cmds) by its argument, matching braces."""
    pat = re.compile(r"\\(?:" + "|".join(cmds) + r")\s*\{")
    out, pos = [], 0
    while (m := pat.search(tex, pos)):
        depth, i = 1, m.end()
        while i < len(tex) and depth:
            c = tex[i]
            if c == "\\":
                i += 2
                continue
            depth += (c == "{") - (c == "}")
            i += 1
        if depth:                       # unbalanced: leave the rest untouched
            break
        out.append(tex[pos:m.start()] + unwrap(tex[m.end():i - 1], cmds))
        pos = i
    return "".join(out) + tex[pos:]


def formula_key(tex: str) -> str:
    """The formula of a display: no labels, number switches, diff commands, comments or spaces."""
    tex = re.sub(r"%[^\n]*", "", tex)
    tex = unwrap(tex, ("DIFadd", "DIFdel", "DIFaddFL", "DIFdelFL"))
    tex = re.sub(r"\\label\s*\{[^}]*\}|\\(?:notag|nonumber)\b|\\DIF\w+", "", tex)
    tex = re.sub(r"\\begin\{(?:" + DISPLAY_ENVS + r")\*?\}|\\end\{(?:" + DISPLAY_ENVS + r")\*?\}"
                 r"|\\\[|\\\]", "", tex)
    # latexdiff braces one-token fraction arguments (\frac13 becomes \frac{1}{3})
    tex = re.sub(r"\\([dt]?frac)\s*(?:\{([^{}]*)\}|(\w))\s*(?:\{([^{}]*)\}|(\w))",
                 lambda m: "\\%s{%s}{%s}" % (m[1], m[2] if m[2] is not None else m[3],
                                             m[4] if m[4] is not None else m[5]), tex)
    return re.sub(r"\s+", "", tex)


TAG = re.compile(r"\\tag\*?\s*\{")
NOTAG = re.compile(r"\\(?:notag|nonumber)\b")


def split_rows(body: str) -> list[list[str]]:
    """The rows of a display body as [text, separator] pairs (separator "\\\\" or ""), so that
    joining them gives the body back; row breaks inside nested environments or braces stay put."""
    depth, rows = 0, [["", ""]]
    for tok in re.split(r"(\\begin\{[^}]*\}|\\end\{[^}]*\}|\\\\|\\[{}]|[{}])", body):
        if tok.startswith("\\begin") or tok == "{":
            depth += 1
        elif tok.startswith("\\end") or tok == "}":
            depth -= 1
        elif tok == "\\\\" and depth == 0:
            rows[-1][1] = tok
            rows.append(["", ""])
            continue
        rows[-1][0] += tok
    if len(rows) > 1 and not re.sub(r"%[^\n]*", "", rows[-1][0]).strip():
        rows[-2][0] += rows[-2][1] + rows[-1][0]      # a trailing \\ starts no row
        rows[-2][1] = ""
        rows.pop()
    return rows


def row_numbers(env: str, star: str, body: str) -> list[bool]:
    """Whether each row of a display prints an equation number."""
    rows = [r for r, _ in split_rows(body)]
    if star or env == "displaymath" or not env:
        return [bool(TAG.search(r)) for r in rows]
    if env in ("equation", "multline"):        # one number, on the last line
        one = bool(TAG.search(body)) or not NOTAG.search(body)
        return [False] * (len(rows) - 1) + [one]
    return [bool(TAG.search(r)) or not NOTAG.search(r) for r in rows]


def display_parts(m: re.Match) -> tuple[str, str, str]:
    return (m.group(1), m.group(2), m.group(3)) if m.group(1) else ("", "", m.group(4))


def only_display(tex: str):
    """The single display making up `tex` (diff commands aside), or None."""
    return DISPLAY.fullmatch(re.sub(r"%[^\n]*", "", tex).strip())


def old_numbering(old_tex: str) -> dict[str, list[bool]]:
    """Which rows of each baseline formula print a number (keyed by formula_key)."""
    found: dict[str, list[bool]] = {}
    for m in DISPLAY.finditer(old_tex):
        env, star, body = display_parts(m)
        found.setdefault(formula_key(body), row_numbers(env, star, body))
    return found


def collapse_number_only(diff: str, old_tex: str) -> tuple[str, int, int]:
    """Collapse deleted/added display pairs that differ only in numbering or labels.

    A row that gained a number gets \\DIFnumrow (the PDF marks its tag) and its index goes
    to \\DIFnumbegin{rows} (the HTML preview marks those tags). Returns the diff, the number
    of displays marked as newly numbered and the number of label-only pairs made plain."""
    old_nums = old_numbering(old_tex)
    numbered = relabelled = 0

    def repl(m: re.Match) -> str:
        nonlocal numbered, relabelled
        key = formula_key(m.group("old"))
        if (not key or key != formula_key(m.group("new")) or key not in old_nums
                or not only_display(m.group("old")) or not only_display(m.group("new"))):
            return m.group(0)
        new = unwrap(m.group("new"), ("DIFadd", "DIFaddFL"))
        new = re.sub(r"%DIFAUXCMD|\\DIFadd(?:begin|end)(?:FL)?\b ?", "", new).strip()
        d = DISPLAY.search(new)
        env, star, body = display_parts(d)
        now, before = row_numbers(env, star, body), old_nums[key]
        if len(before) != len(now):
            before = [any(before) and n for n in now] if any(before) else [False] * len(now)
        gained = [n and not b for n, b in zip(now, before)]
        if not any(gained):
            relabelled += 1
            return new + " "
        numbered += 1
        rows = split_rows(body)
        for r, g in zip(rows, gained):
            if g:
                r[0] += "\\DIFnumrow "
        body_at = d.start(3) if d.group(1) else d.start(4)
        new = new[:body_at] + "".join(a + s for a, s in rows) + new[body_at + len(body):]
        idx = ",".join(str(k + 1) for k, g in enumerate(gained) if g)
        return "\\DIFnumbegin{" + idx + "}" + new + "\\DIFnumend "
    out = NUMBER_PAIR.sub(repl, diff)
    pre, sep, rest = out.partition("\\begin{document}")
    if sep and "\\DIFnumbegin" not in pre:
        pre += ("\\providecommand{\\DIFnumbegin}[1]{}\\providecommand{\\DIFnumend}{}"
                "\\providecommand{\\DIFnumrow}{}%DIF PREAMBLE\n")
    return pre + sep + rest, numbered, relabelled


# ---------------------------------------------------------------- shadow root

def shadow_root(dest: Path, diff_tex: str) -> None:
    """A paper root whose manuscript is the diff; everything else links to the real paper."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    main_rel = Path(CONFIG["main_tex"])
    build_rel = Path(CONFIG["build_dir"])
    owned = {main_rel.parts[0], "site", build_rel.parts[0], ".agent-runtime", ".git"}
    for p in ROOT.iterdir():
        if p.name not in owned:
            (dest / p.name).symlink_to(p)
    # The directory of the main file and the build directory: link their contents.
    for rel in {main_rel.parent, build_rel}:
        if rel == Path("."):
            continue
        (dest / rel).mkdir(parents=True, exist_ok=True)
        src = ROOT / rel
        for p in src.iterdir() if src.is_dir() else []:
            if (dest / rel / p.name).exists() or p.name == main_rel.name or rel / p.name == build_rel:
                continue
            if src == ROOT / main_rel.parent and p.name == build_rel.name:
                continue
            (dest / rel / p.name).symlink_to(p)
    (dest / build_rel).mkdir(parents=True, exist_ok=True)
    main_stem = main_rel.stem
    for suffix in (".aux", ".bbl", ".pdf"):
        src = ROOT / build_rel / f"{main_stem}{suffix}"
        if src.exists() and not (dest / build_rel / src.name).exists():
            (dest / build_rel / src.name).symlink_to(src)
    # site/: settings without exact line breaks (the marked copy has no PDF lines)
    (dest / "site").mkdir()
    cfg = json.loads((SITE / "site.json").read_text())
    cfg["exact_line_breaks"] = False
    (dest / "site" / "site.json").write_text(json.dumps(cfg, indent=1))
    for p in SITE.iterdir():
        if p.name not in ("site.json", "manuscript"):
            (dest / "site" / p.name).symlink_to(p)
    # The manuscript: diff preamble, HTML meanings, \input of the body (so the renderer
    # treats the body as a section and applies its label/figure rewriting to it).
    preamble, body = split_doc(diff_tex)
    body_name = (main_rel.parent / "review-diff-body").as_posix()
    (dest / main_rel).parent.mkdir(parents=True, exist_ok=True)
    (dest / main_rel).write_text(preamble + HTML_DIF + "\\begin{document}\n\\input{" + body_name
                                 + "}\n\\end{document}\n")
    (dest / f"{body_name}.tex").write_text(body)


# ---------------------------------------------------------------- render

def render(shadow: Path, manuscript: Path, stage: Path) -> tuple[bool, str, dict]:
    env = {**os.environ, "PREPRINT_SITE_ROOT": str(shadow)}
    r = subprocess.run([sys.executable, str(TOOLS / "render_manuscript.py"), "--output", str(manuscript),
                        "--stage", str(stage), "--passes", "2", "--allow-incomplete"], cwd=shadow, env=env,
                       capture_output=True, text=True)
    meta = {}
    if (manuscript / "meta.json").exists():
        meta = json.loads((manuscript / "meta.json").read_text())
    ok = r.returncode == 0 and (manuscript / "body.html").exists()
    return ok, (r.stderr or r.stdout).strip()[-1500:], meta


DEL_RANGE = re.compile(r'(<span class="difmark" data-dif="del-begin"></span>)(.*?)'
                       r'(<span class="difmark" data-dif="del-end"></span>)', re.S)


def unlabel_deleted(body: str) -> str:
    """A deleted formula keeps no label, tag or anchor id: those belong to its current version."""
    def strip(m: re.Match) -> str:
        inner = re.sub(r"\\label \{[^}]*\}|\\tag \{[^}]*\}", "", m.group(2))
        inner = re.sub(r'\s(?:id|data-label)="[^"]*"', "", inner)
        inner = inner.replace("\\begin {equation}", "\\begin {equation*}").replace(
            "\\end {equation}", "\\end {equation*}")
        return m.group(1) + inner + m.group(3)
    return DEL_RANGE.sub(strip, body)


def display_blocks(body: str) -> str:
    """latexdiff sets a deleted or unlabelled changed display as displaymath, which MathJax
    does not know and render_manuscript leaves inside its paragraph: make it an equation block."""
    def block(m: re.Match) -> str:
        inner = m.group(1).strip()
        math = inner if inner.startswith("\\begin") else f"\\[{inner}\\]"   # a whole align* inside
        return f'</p><div class="eqblock">{math}</div><p class="cont">'
    body = re.sub(r"\\begin \{displaymath\}(.*?)\\end \{displaymath\}", block, body, flags=re.S)
    body = unlabel_deleted(body)
    return re.sub(r'<p class="(?:cont|noindent|indent)"\s*>\s*</p>', "", body)


def build_pdf(shadow: Path, diff_tex: str, out: Path) -> str:
    """Typeset the marked copy (latexdiff's own colours); returns an error or ''."""
    main_rel = Path(CONFIG["main_tex"])
    work = shadow / main_rel.parent / "review-diff-full.tex"
    # A deleted display keeps no label (as in the HTML view): the label belongs to the current
    # version, and amsmath rejects a second \label in a deleted align* row.
    diff_tex = re.sub(r"\\DIFdelbegin\b.*?\\DIFdelend\b",
                      lambda m: re.sub(r"\\label\s*\{[^}]*\}", "", m.group(0)), diff_tex, flags=re.S)
    pre, sep, rest = diff_tex.partition("\\begin{document}")
    work.write_text(pre + PDF_DIF + sep + rest if sep else diff_tex)
    engine = CONFIG.get("pdf_engine", "lualatex")
    bdir = shadow / ".pdfbuild"
    bdir.mkdir(exist_ok=True)
    r = subprocess.run(["latexmk", f"-{engine}", f"-outdir={bdir}", "-interaction=nonstopmode",
                        "-f", str(work.relative_to(shadow))], cwd=shadow, capture_output=True, text=True, timeout=900)
    pdf = bdir / "review-diff-full.pdf"
    if not pdf.exists():
        return "marked PDF failed: " + " ".join((r.stdout or "").strip().splitlines()[-3:])
    shutil.copy2(pdf, out / "diff.pdf")
    return ""


# ---------------------------------------------------------------- annotations
#
# Private sidecar (JSON; never committed or published; see SKILL.md "Hover explanations"):
#   {"schema": "preview-review-annotations/1",
#    "response_letter": ".agent-runtime/.../response.pdf",        optional, linked from popups
#    "points":  [{"id": "A3", "reviewer": "Reviewer A", "point": 3, "request": "...",
#                 "response": "...", "labels": ["sec:x", "eq:y"], "anchor": "page=4"}],
#    "entries": [{"text": "a snippet of the changed text"  | "label": "eq:y",
#                 "points": ["A3"], "note": "why this change answers it"}]}
# A change is explained by the first entry whose snippet occurs in it or whose label
# encloses it, else by the points whose labels contain its nearest enclosing equation,
# else subsection, else section. Changes explained by nothing are "unexplained".

SCHEMA = "preview-review-annotations/1"
TOKEN = re.compile(r'<h3\b|<h4\b|<span class="lbl" id="([^"]+)"|<div class="eqblock"( id="([^"]+)")?|</div>'
                   r'|<span class="difmark" data-dif="(add|del|num)-(begin|end)"(?: data-rows="[^"]*")?></span>')


def number_hunks(body: str) -> tuple[str, list[dict]]:
    """Give each begin/end marker pair a data-hunk number; return the hunks with their contexts."""
    hunks: list[dict] = []
    sec = sub = None
    level = 3
    eq_stack: list[str | None] = []
    in_heading: list[dict] = []
    heading_open = False
    open_h: dict[str, dict] = {}
    out, pos = [], 0
    eqp = CONFIG.get("equation_label_prefix", "eq:")
    for m in TOKEN.finditer(body):
        tok = m.group(0)
        if tok == "<h3":
            sec = sub = None
            level, in_heading, heading_open = 3, [], True
        elif tok == "<h4":
            sub, level, in_heading, heading_open = None, 4, [], True
        elif m.group(1):
            lab = m.group(1)
            if not lab.startswith((eqp, "fig:", "tab:")):
                if level == 4:
                    sub = sub or lab
                else:
                    sec = sec or lab
                for h in in_heading:        # a change in the heading belongs to its own section
                    h["sub"], h["sec"] = sub, sec
                in_heading, heading_open = [], False
        elif tok.startswith('<div class="eqblock"'):
            eq_stack.append(m.group(3))
            for h in open_h.values():          # an equation that starts inside a change
                h["eq"] = h["eq"] or m.group(3)
        elif tok == "</div>":
            if eq_stack:
                eq_stack.pop()
        elif m.group(4):
            kind, edge = m.group(4), m.group(5)
            if edge == "begin":
                h = {"n": len(hunks), "kind": kind, "eq": next((e for e in reversed(eq_stack) if e), None),
                     "sub": sub, "sec": sec, "start": m.end()}
                hunks.append(h)
                if heading_open:
                    in_heading.append(h)
                open_h[kind] = h
            else:
                h = open_h.pop(kind, None)
                if h is None:
                    continue
                h["end"] = m.start()
            n = (open_h.get(kind) or h)["n"]
            out.append(body[pos:m.start()])
            out.append(tok.replace("></span>", f' data-hunk="{n}"></span>'))
            pos = m.end()
    out.append(body[pos:])
    for h in hunks:
        h.pop("start", None)
        h.pop("end", None)
        h["text"] = ""
    marks = list(re.finditer(r'data-dif="(add|del|num)-(begin|end)"(?: data-rows="[^"]*")? data-hunk="(\d+)"', "".join(out)))
    joined = "".join(out)
    starts = {}
    for mk in marks:
        n = int(mk.group(3))
        if mk.group(2) == "begin":
            starts[n] = joined.index(">", mk.end()) + 1          # after the begin marker's tag
        elif n in starts:
            t = re.sub(r"<[^>]+>", " ", joined[starts[n]:joined.rfind("<", 0, mk.start())])
            hunks[n]["text"] = re.sub(r"\s+", " ", html_unescape(t)).strip()
    # A deleted display directly before its new version shares the new version's equation.
    for a, b in zip(hunks, hunks[1:]):
        if a["kind"] == "del" and not a["eq"] and b["eq"] and b["kind"] == "add":
            a["eq"] = b["eq"]
    return joined, hunks


def html_unescape(t: str) -> str:
    import html
    return html.unescape(t)


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip().lower()


def labels_of(point: dict) -> list[str]:
    labs = point.get("labels") or []
    if isinstance(labs, str):
        import ast
        try:
            labs = ast.literal_eval(labs)
        except (ValueError, SyntaxError):
            labs = re.findall(r"[A-Za-z]+:[^\s,'\"\]]+", labs)
    return [l for l in labs if isinstance(l, str)]


def resolve(hunks: list[dict], sidecar: dict) -> dict:
    points = {p["id"]: p for p in sidecar.get("points", []) if isinstance(p, dict) and p.get("id")}
    by_label: dict[str, list[str]] = {}
    for pid, p in points.items():
        for lab in labels_of(p):
            by_label.setdefault(lab, []).append(pid)
    entries = [e for e in sidecar.get("entries", []) if isinstance(e, dict)]
    out = []
    for h in hunks:
        ctx = [c for c in (h["eq"], h["sub"], h["sec"]) if c]
        rec = {"n": h["n"], "kind": h["kind"], "context": ctx, "points": [], "note": "", "by": "none"}
        for e in entries:
            hit = (e.get("text") and norm(e["text"]) in norm(h["text"])) or (e.get("label") in ctx)
            if hit:
                rec.update(points=[p for p in e.get("points", []) if p in points], note=e.get("note", ""),
                           by="text" if e.get("text") else "entry-label")
                break
        else:
            for c in ctx:
                if c in by_label:
                    rec.update(points=by_label[c], by=f"label {c}")
                    break
        rec["explained"] = bool(rec["points"] or rec["note"])
        out.append(rec)
    public = {pid: {k: p.get(k) for k in ("id", "reviewer", "point", "request", "response", "anchor", "link")
                    if p.get(k) is not None} for pid, p in points.items()}
    return {"points": public, "hunks": out, "letter": bool(sidecar.get("response_letter")),
            "unexplained": sum(not r["explained"] for r in out)}


def coverage(hunks: list[dict], sidecar: dict, res: dict) -> dict:
    """How well the sidecar explains the changes: the unexplained ones with their text, entries
    that match nothing (stale), text entries that match many changes (too broad: matching
    ignores case, so a snippet such as "\\(H\\)" also hits every "\\(h\\)"), and changes per point."""
    entries = [e for e in sidecar.get("entries", []) if isinstance(e, dict)]
    unexplained = [{"n": h["n"], "kind": h["kind"], "context": r["context"], "text": h["text"][:200]}
                   for h, r in zip(hunks, res["hunks"]) if not r["explained"]]
    unused, broad = [], []
    for e in entries:
        if e.get("text"):
            hits = sum(norm(e["text"]) in norm(h["text"]) for h in hunks)
            if hits > 3:
                broad.append({"text": e["text"], "changes": hits})
        else:
            hits = sum(e.get("label") in (h["eq"], h["sub"], h["sec"]) for h in hunks)
        if not hits:
            unused.append(e.get("text") or e.get("label") or "")
    per_point: dict[str, int] = {}
    for r in res["hunks"]:
        for p in r["points"]:
            per_point[p] = per_point.get(p, 0) + 1
    return {"changes": len(hunks), "unexplained": unexplained, "unused_entries": unused,
            "broad_text_entries": broad,
            "per_point": {pid: per_point.get(pid, 0) for pid in res["points"]}}


def format_coverage(cov: dict) -> str:
    lines = [f"{cov['changes']} changes, {len(cov['unexplained'])} unexplained"]
    for u in cov["unexplained"]:
        lines.append(f"  unexplained #{u['n']} {u['kind']} {' < '.join(u['context']) or '(no section)'}: "
                     f"{u['text'][:100] or '(empty marker)'}")
    lines += [f"  stale entry (matches nothing): {k}" for k in cov["unused_entries"]]
    lines += [f"  broad text entry ({b['changes']} changes): {b['text']}" for b in cov["broad_text_entries"]]
    silent = [p for p, n in cov["per_point"].items() if not n]
    if silent:
        lines.append("  points explaining no change: " + ", ".join(silent))
    return "\n".join(lines)


def draft_sidecar(matrix: dict, letter: str = "") -> dict:
    """A first sidecar from a response matrix: points with id, concern, response and labels.

    "B4" is Reviewer B, point 4; any other id keeps its reviewer letter ("B-edit-1" is
    Reviewer B, unnumbered) or its own name ("Editor")."""
    pts = []
    for p in matrix.get("points", []):
        pid = str(p.get("id", ""))
        m = re.fullmatch(r"([A-Za-z]+)\s*(\d+)", pid)
        who = re.match(r"[A-Za-z]+", pid)
        name = who.group(0) if who else ""
        pts.append({"id": pid, "reviewer": f"Reviewer {name}" if len(name) == 1 else name,
                    "point": int(m.group(2)) if m else None,
                    "request": p.get("concern", ""), "response": p.get("response", ""),
                    "labels": labels_of(p)})
    return {"schema": SCHEMA, "response_letter": letter, "points": pts, "entries": []}


def load_sidecar(path: Path) -> dict:
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get("schema", SCHEMA) != SCHEMA:
        raise RuntimeError(f"{path}: not a {SCHEMA} sidecar")
    return data


def run(baseline: str, out: Path, want_pdf: bool = False, log=print, annotations: Path | None = None) -> dict:
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    ref = resolve_ref(ROOT, baseline)
    main = CONFIG["main_tex"]
    old = flatten(reader_git(ROOT, ref), main)
    new = flatten(reader_worktree(ROOT), main)
    work = out / "work"
    work.mkdir(exist_ok=True)
    (work / "old.tex").write_text(old)
    (work / "new.tex").write_text(new)
    manuscript, stage = out / "manuscript.new", out / "stage"
    tried = []
    result = None
    for name, extra in TIERS:
        try:
            diff = latexdiff(work / "old.tex", work / "new.tex", extra) if extra is not None \
                else paragraph_diff(old, new)
            if extra is not None:
                (work / "diff-raw.tex").write_text(diff)
                diff, _, _ = collapse_number_only(diff, old)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            tried.append(f"{name}: {exc}")
            continue
        (work / "diff.tex").write_text(diff)
        shadow_root(out / "root", diff)
        shutil.rmtree(manuscript, ignore_errors=True)
        ok, msg, meta = render(out / "root", manuscript, stage)
        errors = len(meta.get("tex_errors", [])) if ok else None
        if ok and errors == 0:
            result = (name, diff, meta)
            break
        tried.append(f"{name}: " + (f"{errors} TeX errors in the render" if ok else "render failed: "
                                    + msg.splitlines()[-1] if msg else "render failed"))
        if ok and name == TIERS[-1][0]:
            result = (name, diff, meta)      # the last tier: keep a page with errors noted
    if result is None:
        raise RuntimeError("marked copy failed in every tier:\n" + "\n".join(tried))
    name, diff, meta = result
    body_html = manuscript / "body.html"
    tagged, hunks = number_hunks(display_blocks(body_html.read_text()))
    body_html.write_text(tagged)
    # Explanations stay outside manuscript/ (which becomes the marked site): watch.py serves
    # them from here to the local preview only.
    (out / "annotations.json").unlink(missing_ok=True)
    (out / "coverage.json").unlink(missing_ok=True)
    if annotations:
        try:
            side = load_sidecar(annotations)
            res = resolve(hunks, side)
            (out / "annotations.json").write_text(json.dumps(res, indent=1) + "\n")
            (out / "coverage.json").write_text(json.dumps(coverage(hunks, side, res), indent=1) + "\n")
        except (OSError, ValueError, RuntimeError) as exc:
            tried.append(f"annotations: {exc}")
    _, body = split_doc(diff)
    meta.setdefault("macros", {}).update(MATHJAX_DIF)
    info = {"baseline": baseline, "baseline_commit": ref, "method": name, "fallbacks": tried,
            "changes": count_changes(body), "built": time.strftime("%Y-%m-%d %H:%M:%S"),
            "seconds": round(time.time() - t0, 1), "pdf": False, "hunks": len(hunks)}
    meta["review"] = info
    (manuscript / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    if want_pdf:
        err = build_pdf(out / "root", diff, manuscript)
        info["pdf"] = not err
        if err:
            info["pdf_error"] = err
        meta["review"] = info
        (manuscript / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    live = out / "manuscript"
    shutil.rmtree(live, ignore_errors=True)
    manuscript.rename(live)
    (out / "review.json").write_text(json.dumps(info, indent=1) + "\n")
    log(f"marked copy vs {baseline} ({ref[:7]}): {info['changes']['added']} additions, "
        f"{info['changes']['deleted']} deletions, {name}, {info['seconds']} s")
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--baseline", default="", help="Git ref (commit or tag) of the reviewed version")
    ap.add_argument("--output", default="", help="working directory (manuscript/ is written inside)")
    ap.add_argument("--pdf", action="store_true", help="also typeset the marked copy as diff.pdf")
    ap.add_argument("--annotations", help="private sidecar of change explanations (JSON)")
    ap.add_argument("--draft-from", metavar="MATRIX",
                    help="write a first --annotations sidecar from a response matrix, then exit")
    ap.add_argument("--letter", default="", help="with --draft-from: the response letter to link")
    ap.add_argument("--force", action="store_true", help="with --draft-from: overwrite the sidecar")
    ap.add_argument("--report", action="store_true",
                    help="print the sidecar's coverage (unexplained changes, stale or broad entries); "
                         "with --output alone, report the last build there (e.g. .agent-runtime/preview/marked)")
    args = ap.parse_args()
    if args.report and args.output and not args.baseline:
        cov = Path(args.output) / "coverage.json"
        if not cov.is_file():
            print(f"{cov} not found: build with --annotations first", file=sys.stderr)
            return 1
        print(format_coverage(json.loads(cov.read_text())))
        return 0
    if not args.draft_from and not (args.baseline and args.output):
        ap.error("--baseline and --output are required")
    if args.draft_from:
        if not args.annotations:
            ap.error("--draft-from needs --annotations")
        dest = Path(args.annotations)
        if dest.exists() and not args.force:
            print(f"{dest} exists; pass --force to overwrite", file=sys.stderr)
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        side = draft_sidecar(json.loads(Path(args.draft_from).read_text()), args.letter)
        dest.write_text(json.dumps(side, indent=1) + "\n")
        print(f"wrote {dest}: {len(side['points'])} points")
        return 0
    try:
        run(args.baseline, Path(args.output).resolve(), args.pdf,
            annotations=Path(args.annotations).resolve() if args.annotations else None)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    cov = Path(args.output) / "coverage.json"
    if args.report and cov.is_file():
        print(format_coverage(json.loads(cov.read_text())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
