#!/usr/bin/env python3
"""Render the active LaTeX manuscript to an HTML fragment for the companion site.

Run locally (needs TeX Live with tex4ht and poppler's pdftocairo) after the PDF
build has produced build/main.aux and build/main.bbl:

    latexmk -lualatex -outdir=build main.tex
    python3 .agent/shared/tools/preprint_site/render_manuscript.py   # from the paper repository root

Writes, under site/manuscript/ (committed, so CI needs no TeX):
  body.html   the manuscript body; display equations are wrapped in
              <div class="eqblock" id="eq:..."> blocks and every label carries an
              element id equal to its LaTeX label
  meta.json   title, author, label -> number map, figure list, MathJax macros
  fig/*.png   figures rasterized from the build PDFs, and fig/*.svg vector
              copies for the enlarged figure view; a matplotlib PGF figure
              (\import{dir/}{x.pgf} or \input{x.pgf}) is taken from the
              x.pdf that texfig.save() writes beside it

Equation numbers are taken from the PDF build's main.aux and inserted as \\tag,
so the HTML numbering always matches the PDF. empheq displays are staged as
plain equations with a framed body (see empheq_displays). A render with TeX
errors, or that lost a labelled item the PDF has, exits with status 2
(--allow-incomplete: 0) and is recorded as "complete": false in meta.json.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import concurrent.futures
import contextlib
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from siteconfig import CONFIG, ROOT, expand_input_macros  # noqa: E402
from texmacros import braced, manuscript_defs, mathjax_macros  # noqa: E402

ANCHORS = "|".join(re.escape(p) for p in CONFIG["anchor_label_prefixes"]) or r"(?!)"

OUT = ROOT / "site" / "manuscript"
MAIN = Path(CONFIG["main_tex"]).stem
BUILD = ROOT / CONFIG["build_dir"]
AUX = BUILD / f"{MAIN}.aux"
BBL = BUILD / f"{MAIN}.bbl"
MACROS = Path(CONFIG["macros_tex"]).with_suffix("").as_posix()
PREFIX = CONFIG["equation_label_prefix"]


def active_sections(main: str) -> list[str]:
    """Return section files reachable from main.tex through \\input."""
    seen: list[str] = []

    def walk(text: str) -> None:
        for name in re.findall(r"\\(?:input|include)\{([^}]+)\}", text):
            if name.endswith(".pgf") or "#" in name:   # a figure, or a macro parameter
                continue
            name = name[:-4] if name.endswith(".tex") else name
            if name == MACROS or name in seen:
                continue
            path = ROOT / f"{name}.tex"
            if not path.is_file():   # the other branch of an \IfFileExists fallback
                continue
            seen.append(name)
            walk(expand_input_macros(path.read_text()))

    walk(expand_input_macros(main))
    return seen


def figure_files(sections: list[str]) -> list[Path]:
    """Graphics the sections include: each PDF, and each PGF figure with its PDF."""
    files: list[Path] = []
    for name in sections:
        try:
            text = expand_input_macros((ROOT / f"{name}.tex").read_text())
        except FileNotFoundError:
            continue
        for m in re.finditer(r"\\import\{([^}]*)\}\{([^}]+\.pgf)\}|\\input\{([^}]+\.pgf)\}", text):
            spec = f"{m.group(1).rstrip('/')}/{m.group(2)}" if m.group(2) else m.group(3)
            files += [ROOT / spec, (ROOT / spec).with_suffix(".pdf")]
        files += [ROOT / f for f in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+\.pdf)\}", text)]
    return files


def aux_labels() -> dict[str, str]:
    """Label -> printed number from the PDF build's aux; a \\tag{A} is recorded as {A}."""
    labels = {}
    aux = AUX.read_text()
    for m in re.finditer(r"\\newlabel\{([^}]+)\}\{(?=\{)", aux):
        try:
            value, _ = braced(aux, m.end())
        except ValueError:
            continue
        if value.startswith("{"):
            with contextlib.suppress(ValueError):
                inner, end = braced(value, 0)
                if end == len(value):
                    value = inner
        labels[m.group(1)] = value
    return labels


def rasterize(spec: str, opts: str, stage: Path, fig_out: Path) -> str:
    src = ROOT / spec
    page = re.search(r"page=(\d+)", opts or "")
    page_no = int(page.group(1)) if page else 1
    stem = src.stem + (f"-p{page_no}" if page else "")
    png = fig_out / f"{stem}.png"
    svg = fig_out / f"{stem}.svg"
    if not png.exists() or png.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(
            ["pdftocairo", "-png", "-transp", "-r", "170", "-f", str(page_no), "-l", str(page_no),
             "-singlefile", str(src), str(png.with_suffix(""))],
            check=True,
        )
    # A vector copy for the enlarged view (manuscript.js opens it in place of the PNG).
    if not svg.exists() or svg.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["pdftocairo", "-svg", "-f", str(page_no), "-l", str(page_no),
                        str(src), str(svg)], check=True)
    shutil.copy(png, stage / "fig" / png.name)
    subprocess.run(["extractbb", png.name], cwd=stage / "fig", check=True)
    return f"fig/{png.name}"


def pgf_figure(spec: str) -> tuple[str, str]:
    """The PDF beside a matplotlib PGF figure, and its printed width option.

    texfig.save() writes x.pgf and x.pdf from one TeX typesetting, at the
    printed size, so the PDF is the figure exactly as the manuscript sets it.
    """
    pgf = ROOT / spec
    pdf = pgf.with_suffix(".pdf")
    stale = pdf.is_file() and pgf.is_file() and pdf.stat().st_mtime < pgf.stat().st_mtime - 1
    if (stale or not pdf.is_file()) and CONFIG.get("pgf_without_pdf") == "typeset":
        pdf = typeset_pgf(pgf)
    if not pdf.is_file():
        sys.exit(f"render_manuscript: {spec} has no {pdf.name} beside it; "
                 "re-run its generator with texfig.save()")
    if pgf.is_file() and pdf.stat().st_mtime < pgf.stat().st_mtime - 1:
        sys.exit(f"render_manuscript: {pdf.relative_to(ROOT)} is older than {spec}; "
                 "re-run its generator with texfig.save()")
    info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True).stdout
    width_bp = float(re.search(r"Page size:\s+([\d.]+)", info).group(1))
    return str(pdf.relative_to(ROOT)), f"width={width_bp * 72.27 / 72:.2f}pt"


def typeset_pgf(pgf: Path) -> Path:
    """Set a PGF figure that has no PDF beside it on its own page, cached by modification time."""
    cache = ROOT / ".agent-runtime" / "pgf-figures"
    cache.mkdir(parents=True, exist_ok=True)
    pdf = cache / f"{pgf.stem}.pdf"
    if pdf.is_file() and pdf.stat().st_mtime >= pgf.stat().st_mtime:
        return pdf
    preamble = "\n".join(CONFIG.get("pgf_preamble", []))
    (cache / f"{pgf.stem}.tex").write_text(
        "\\documentclass{standalone}\n\\usepackage{pgf}\n" + preamble +
        "\n\\providecommand{\\mathdefault}[1]{#1}\n\\begin{document}\n"
        f"\\input{{{pgf.name}}}\n\\end{{document}}\n")
    engine = CONFIG.get("pdf_engine", "lualatex")
    run = subprocess.run([engine, "-interaction=nonstopmode", "-halt-on-error",
                          f"-output-directory={cache}", str(cache / f"{pgf.stem}.tex")],
                         cwd=pgf.parent, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if run.returncode != 0 or not pdf.is_file():
        sys.exit(f"render_manuscript: typesetting {pgf.relative_to(ROOT)} alone failed; see "
                 f"{(cache / (pgf.stem + '.log')).relative_to(ROOT)}")
    return pdf


APPENDIX_TYPES = ("appendix", "subappendix", "subsubappendix")


def cref_names(kind: str) -> tuple[str, str]:
    """cleveref's lower- and upper-case names for a reference type, from \\crefname and
    \\Crefname in the main file or macro file, else cleveref's noabbrev defaults."""
    src = ""
    for f in (ROOT / CONFIG["main_tex"], ROOT / CONFIG["macros_tex"]):
        with contextlib.suppress(OSError):
            src += f.read_text()
    lower = re.search(r"\\crefname\{" + kind + r"\}\{([^}]*)\}", src)
    upper = re.search(r"\\Crefname\{" + kind + r"\}\{([^}]*)\}", src)
    low = lower.group(1) if lower else "appendix"
    return low, upper.group(1) if upper else low[:1].upper() + low[1:]


def cref_by_type(text: str, labels: dict[str, str]) -> str:
    """tex4ht's sectioning hides the appendix counter from cleveref, so a \\cref to an
    appendix would read "section B". Write the reference with the type the PDF build
    recorded (the label's @cref entry in main.aux), in cleveref's wording."""
    def ref(m: re.Match) -> str:
        label = m.group(2)
        kind = re.match(r"\[([^\]]*)\]", labels.get(label + "@cref", ""))
        if not kind or kind.group(1) not in APPENDIX_TYPES:
            return m.group(0)
        low, up = cref_names(kind.group(1))
        return f"{up if m.group(1) == 'C' else low}~\\ref{{{label}}}"

    return re.sub(r"\\(c|C)ref\{([^},]+)\}", ref, text)


# empheq displays for the HTML only. tex4ht's MathJax mode has no empheq support, so an
# empheq display stops LaTeX in the middle of the paragraph and everything after it
# (equations, sections, labels) is lost; MathJax's own empheq knows only left= and right=.
# Each one is staged as an ordinary equation that tex4ht passes to MathJax verbatim:
# the box becomes a CSS border drawn by MathJax around the equation body (any box macro
# is drawn as this one frame), and each numbered row keeps the PDF's number at the
# right margin, beside its row, outside the frame.
EMPHEQ_FRAME = "\\class{eqframe}{\\bbox[border:1px solid;padding:3pt]{%s}}"
EMPHEQ_INNER = {"equation": None, "align": "aligned", "flalign": "aligned", "gather": "gathered",
                "multline": "multlined", "alignat": "alignedat", "xalignat": "alignedat"}
EMPHEQ_DELIMS = {"brace": ("\\{", "\\}"), "brack": ("[", "]"), "paren": ("(", ")"),
                 "angle": ("\\langle", "\\rangle"), "vert": ("|", "|"), "Vert": ("\\|", "\\|"),
                 "ceil": ("\\lceil", "\\rceil"), "floor": ("\\lfloor", "\\rfloor")}


def _scan_top_level(text: str):
    """Yield (index, token) for each top-level \\\\ and & of a math body: not inside
    braces, brackets of a row separator, or a nested \\begin ... \\end environment."""
    depth = env = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            if text.startswith("\\\\", i):
                if depth == 0 and env == 0:
                    yield i, "\\\\"
                i += 2
                continue
            m = re.match(r"\\(begin|end)\s*\{[^}]*\}|\\[A-Za-z@]+|\\.", text[i:], re.S)
            if m.group(1):
                env += 1 if m.group(1) == "begin" else -1
            i += m.end()
            continue
        if ch == "%":                       # a comment runs to the end of the line
            nl = text.find("\n", i)
            i = len(text) if nl < 0 else nl + 1
            continue
        depth += ch == "{"
        depth -= ch == "}"
        if ch == "&" and depth == 0 and env == 0:
            yield i, "&"
        i += 1


def _rows(body: str) -> tuple[list[str], list[str]]:
    """Split a math body into its top-level rows and the separators between them
    (\\\\ with any * and [spacing])."""
    rows, seps, start = [], [], 0
    for i, tok in _scan_top_level(body):
        if tok != "\\\\" or i < start:
            continue
        m = re.match(r"\\\\\*?(\s*\[[^\]]*\])?", body[i:])
        rows.append(body[start:i])
        seps.append("\\\\" + (m.group(1).strip() if m.group(1) else ""))
        start = i + m.end()
    rows.append(body[start:])
    if len(rows) > 1 and not rows[-1].strip():     # a trailing \\ ends no row
        rows.pop()
        seps.pop()
    return rows, seps


def _without_columns(row: str) -> str:
    """A row's math with its top-level alignment points removed (for a phantom)."""
    cut = [i for i, tok in _scan_top_level(row) if tok == "&"]
    return "".join(row[a + 1:b] for a, b in zip([-1] + cut, cut + [len(row)]))


def _empheq_side(tex: str, side: str) -> str:
    """empheq's \\empheql<delim> / \\empheqbigl<delim> as plain \\left / \\bigl delimiters."""
    def delim(m: re.Match) -> str:
        pair = EMPHEQ_DELIMS[m.group(3)]
        d = pair[0] if m.group(2) == "l" else pair[1]
        return (f"\\big{m.group(2)}{d}" if m.group(1) else
                ("\\left" if m.group(2) == "l" else "\\right") + d)
    return re.sub(r"\\empheq(big)?([lr])(" + "|".join(EMPHEQ_DELIMS) + r")(?![A-Za-z])", delim, tex)


def empheq_displays(text: str, labels: dict[str, str]) -> str:
    """Stage every empheq display as an equation MathJax can set (see EMPHEQ_FRAME).

    Runs after equation labels have their PDF \\tag; a row's number is its \\tag, else
    the PDF number of its label. One numbered row keeps a real \\tag. Several are set
    as one stacked \\tag* whose entries carry a \\vphantom of their row, so each number
    sits level with its row at the right margin. Labels stay on the display for anchors.
    """
    out, pos = [], 0
    for m in re.finditer(r"\\begin\s*\{empheq\}", text):
        if m.start() < pos:
            continue
        i = m.end()
        while i < len(text) and text[i].isspace():
            i += 1
        opts = ""
        if i < len(text) and text[i] == "[":
            depth, j = 0, i
            while j < len(text):
                depth += text[j] in "[{"
                depth -= text[j] in "]}"
                j += 1
                if depth == 0:
                    break
            opts, i = text[i + 1:j - 1], j
        while i < len(text) and text[i].isspace():
            i += 1
        env_spec, i = braced(text, i)
        end = re.compile(r"\\end\s*\{empheq\}").search(text, i)
        if not end:
            sys.exit("render_manuscript: an empheq display has no \\end{empheq}")
        out.append(text[pos:m.start()])
        out.append(_empheq_equation(opts, env_spec.strip(), text[i:end.start()], labels))
        pos = end.end()
    out.append(text[pos:])
    return "".join(out)


def _empheq_equation(opts: str, env_spec: str, body: str, labels: dict[str, str]) -> str:
    env, _, ncols = env_spec.partition("=")
    base = env.strip().rstrip("*")
    if base not in EMPHEQ_INNER:
        sys.exit(f"render_manuscript: empheq around {{{env_spec}}} is not supported in the HTML render")
    options: dict[str, str] = {}
    cuts = [i for i, tok in _scan_top_level(opts.replace(",", "&")) if tok == "&"]
    for part in (opts[a + 1:b] for a, b in zip([-1] + cuts, cuts + [len(opts)])):
        key, _, value = part.partition("=")
        if key.strip():
            options[key.strip()] = value.strip()
    framed = any(k in options for k in ("box", "innerbox", "outerbox", "marginbox"))
    left = _empheq_side(options.get("left", ""), "l")
    right = _empheq_side(options.get("right", ""), "r")
    if "\\left" in left and "\\right" not in right:
        right += "\\right."
    elif "\\right" in right and "\\left" not in left:
        left = "\\left." + left

    rows, seps = _rows(body) if EMPHEQ_INNER[base] else ([body], [])
    tags: list[str | None] = []
    found: list[str] = []
    clean_rows = []
    for row in rows:
        row_labels = re.findall(r"\\label\s*\{([^}]*)\}", row)
        found += row_labels
        tag = None
        # The author's \tag, or the PDF number the label pass added (there may be both).
        while t := re.search(r"\\tag(\*?)\s*\{", row):
            content, after = braced(row, t.end() - 1)
            tag = tag or (content, bool(t.group(1)))
            row = row[:t.start()] + row[after:]
        if not tag and not re.search(r"\\(?:nonumber|notag)\b", row):
            number = next((labels[l] for l in row_labels if l in labels), None)
            if number:
                tag = (number, False)
        row = re.sub(r"\\label\s*\{[^}]*\}|\\(?:nonumber|notag)\b", "", row)
        clean_rows.append(row.strip())
        tags.append(tag)

    inner = EMPHEQ_INNER[base]
    if inner:
        cols = "{" + ncols.strip() + "}" if inner == "alignedat" else ""
        joined = "".join(r + (" " + s + " " if k < len(seps) else "") for k, (r, s) in
                         enumerate(zip(clean_rows, seps + [""])))
        math = f"\\begin{{{inner}}}{cols}{joined}\\end{{{inner}}}"
    else:
        math = clean_rows[0]
    if framed:
        math = EMPHEQ_FRAME % math
    math = f"{left}{math}{right}"

    numbered = [t for t in tags if t]
    if not numbered:
        tag_tex, name = "", "equation*"
    elif len(rows) == 1:
        content, star = numbered[0]
        tag_tex, name = f"\\tag{'*' if star else ''}{{{content}}}", "equation"
    else:
        stack = "gathered" if inner in ("gathered", "multlined") else "aligned"
        amp = "" if stack == "gathered" else "&"
        entries = []
        for k, (row, tag) in enumerate(zip(clean_rows, tags)):
            mark = "" if not tag else f"\\text{{{tag[0] if tag[1] else '(' + tag[0] + ')'}}}"
            entries.append(f"{amp}\\vphantom{{\\displaystyle {_without_columns(row)}}}{mark}"
                           + (seps[k] if k < len(seps) else ""))
        tag_tex = f"\\tag*{{$\\begin{{{stack}}}{''.join(entries)}\\end{{{stack}}}$}}"
        name = "equation"
    label_tex = "".join(f"\\label{{{l}}}" for l in found)
    return f"\\begin{{{name}}}\n{math}\n{tag_tex}{label_tex}\n\\end{{{name}}}"


def prepare_source(text: str, labels: dict[str, str], stage: Path, figures: list) -> str:
    text = expand_input_macros(text)
    text = cref_by_type(text, labels)
    # Equations stay TeX for MathJax, so LaTeX never sees their labels: route single-label
    # \cref, \Cref and \ref to an equation through the \eqref override (cleveref's wording).
    eq = r"\{(" + re.escape(PREFIX) + r"[^},]+)\}"
    text = re.sub(r"\\cref" + eq, r"equation~\\eqref{\1}", text)
    text = re.sub(r"\\Cref" + eq, r"Equation~\\eqref{\1}", text)
    text = re.sub(r"\\ref" + eq, lambda m: labels.get(m.group(1), "??"), text)
    # Equation numbers from the PDF build, so MathJax shows identical tags.
    def tag(m: re.Match) -> str:
        label = m.group(1)
        number = labels.get(label)
        return (f"\\tag{{{number}}}\\label{{{label}}}" if number else m.group(0))

    text = re.sub(r"\\label\{(" + re.escape(PREFIX) + r"[^}]+)\}", tag, text)
    text = empheq_displays(text, labels)

    # Non-equation labels: leave a stable element id for site anchors.
    text = re.sub(
        r"\\label\{((?:" + ANCHORS + r")[^}]+)\}",
        lambda m: f"\\label{{{m.group(1)}}}\\HCode{{<span class=\"lbl\" id=\"{m.group(1)}\"></span>}}",
        text,
    )

    def graphic(m: re.Match) -> str:
        path = rasterize(m.group(2), m.group(1), stage, OUT / "fig")
        figures.append({"source": m.group(2), "png": path, "svg": path[:-4] + ".svg"})
        opts = re.sub(r"page=\d+,?", "", m.group(1) or "").strip(",")
        return f"\\includegraphics[{opts}]{{{path}}}" if opts else f"\\includegraphics{{{path}}}"

    # matplotlib PGF figures: \import{dir/}{x.pgf} or \input{x.pgf}, paths from the root.
    def pgf(m: re.Match) -> str:
        if m.group(2):
            spec = f"{m.group(1).rstrip('/')}/{m.group(2)}" if m.group(1) else m.group(2)
        else:
            spec = m.group(3)
        pdf, width = pgf_figure(spec)
        path = rasterize(pdf, "", stage, OUT / "fig")
        figures.append({"source": spec, "pdf": pdf, "png": path, "svg": path[:-4] + ".svg"})
        return f"\\includegraphics[{width}]{{{path}}}"

    text = re.sub(r"\\import\{([^}]*)\}\{([^}]+\.pgf)\}|\\input\{([^}]+\.pgf)\}", pgf, text)
    return re.sub(r"\\includegraphics(?:\[([^\]]*)\])?\{([^}]+\.pdf)\}", graphic, text)


def anchored_labels(staged: str, labels: dict[str, str]) -> set[str]:
    """Labels of a staged section that the HTML must carry as element ids: equation and
    anchor-prefixed labels (site.json) that the PDF build also recorded."""
    prefixes = (PREFIX, *CONFIG["anchor_label_prefixes"])
    text = "\n".join(re.split(r"(?<!\\)%", line, maxsplit=1)[0] for line in staged.splitlines())
    return {l for l in re.findall(r"\\label\s*\{([^}]+)\}", text)
            if l.startswith(prefixes) and l in labels}


def missing_anchors(body: str, expected: set[str]) -> list[str]:
    """Expected labels with no element id in the HTML: content the render lost."""
    ids = {html.unescape(i) for i in re.findall(r'\bid="([^"]*)"', body)}
    return sorted(expected - ids)


def tex_text(tex: str) -> str:
    """Plain text of a short LaTeX string (names, affiliations)."""
    tex = re.sub(r"\\(?:footnote|thanks)\{.*\}", "", tex)
    tex = tex.replace("\\&", "&").replace("~", " ")
    tex = re.sub(r"\\[a-zA-Z]+\*?", "", tex)
    return re.sub(r"\s+", " ", tex.replace("{", "").replace("}", "")).strip()


GREEK = dict(zip(
    "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi "
    "varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega "
    "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega".split(),
    "αβγδϵεζηθϑικλμνξπϖρϱσςτυϕφχψωΓΔΘΛΞΠΣΥΦΨΩ"))


def title_text(tex: str) -> str:
    """The title for the page heading and <title> (both escaped where written): inline
    math made only of Greek letters ($\\alpha$, \\(\\tau\\), $\\Delta\\omega$) becomes the
    Unicode letters; all other text, including any other TeX, is kept as it was."""
    def greek(m: re.Match) -> str:
        names = re.findall(r"\\([A-Za-z]+)", m.group(1) or m.group(2) or "")
        rest = re.sub(r"\\[A-Za-z]+|[\s{}]", "", m.group(1) or m.group(2) or "")
        if names and not rest and all(n in GREEK for n in names):
            return "".join(GREEK[n] for n in names)
        return m.group(0)
    return re.sub(r"(?<!\\)\$([^$]+?)(?<!\\)\$|\\\((.+?)\\\)", greek, tex)


def authors_and_affiliations(main: str) -> tuple[list, dict]:
    """Authors (with affiliation keys) from authblk or a plain \\author."""
    authors = []
    for m in re.finditer(r"\\author(?:\[([^\]]*)\])?\{", main):
        body, _ = braced(main, m.end() - 1)
        email = re.search(r"mailto:([^}]+)\}", body)
        names = [n for n in re.split(r"\\and", body)] if not m.group(1) else [body]
        for name in names:
            authors.append({"name": tex_text(name),
                            "affiliations": [a.strip() for a in (m.group(1) or "").split(",") if a.strip()],
                            "email": email.group(1) if email and name is names[0] else None})
    affils = {}
    for m in re.finditer(r"\\affil(?:\[([^\]]*)\])?\{", main):
        body, _ = braced(main, m.end() - 1)
        affils[m.group(1) or str(len(affils) + 1)] = tex_text(body)
    return authors, affils


def bib_dois(bib: str) -> dict[str, str]:
    """Map citation key -> DOI for every entry of all.bib that has one."""
    dois = {}
    for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib):
        start = bib.index("{", m.start())
        depth, k = 0, start
        while k < len(bib):
            depth += bib[k] == "{"
            depth -= bib[k] == "}"
            k += 1
            if depth == 0:
                break
        entry = bib[start:k]
        d = re.search(r"\bdoi\s*=\s*[{\"]\s*([^}\"]+?)\s*[}\"]", entry, re.I)
        if d:
            dois[m.group(1)] = re.sub(r"^https?://(dx\.)?doi\.org/", "", d.group(1))
    return dois


def mark_citations(body: str) -> str:
    """Wrap each bracketed citation group in <span class="cite">, as tex4ht does for \\cite.

    tex4ht's natbib support leaves numeric citations bare; the site's citation popups
    find citations through this wrapper, so every citation package yields one markup."""
    def wrap(m: re.Match) -> str:
        return f'<span class="cite">[{m.group(1)}]</span>'
    # Not inside an existing wrapper; a group runs to the first closing bracket.
    return re.sub(r'(?<!<span class="cite">)\[(\s*<a\s+href="#X[^\[\]]*?)\]', wrap, body)


def link_dois(body: str, dois: dict[str, str]) -> tuple[str, int]:
    """Append a DOI hyperlink to each bibliography item whose entry has a DOI."""
    linked = 0

    def item(m: re.Match) -> str:
        nonlocal linked
        para = m.group(0)
        key = re.search(r'id="X([^"]+)"', para)
        doi = dois.get(key.group(1)) if key else None
        # A DOI the bibliography style printed itself (plainnat, ...) becomes the same link.
        printed = re.search(r'<a\s+href="https?://(?:dx\.)?doi\.org/([^"]+)"\s*>.*?</a>', para, re.S)
        if printed:
            linked += 1
            d = html.unescape(printed.group(1))
            return para.replace(printed.group(0), f'<a class="doi" href="https://doi.org/{html.escape(d)}">'
                                f"doi:{html.escape(d)}</a>", 1)
        if not doi or "doi.org" in para:
            return para
        linked += 1
        link = (f' <a class="doi" href="https://doi.org/{html.escape(doi)}">'
                f"doi:{html.escape(doi)}</a>")
        return para[: -len("</p>")] + link + "</p>"

    body = re.sub(r'<p class="bibitem"\s*>.*?</p>', item, body, flags=re.S)
    return body, linked


CFG = r"""\Preamble{xhtml,mathjax,charset=utf-8,fn-in}
\begin{document}
\EndPreamble
"""


def balanced_div_end(body: str, opening: str) -> int:
    """Index just past the <div> matching `opening` (0 if there is none)."""
    m = re.search(opening, body)
    if not m:
        return 0
    depth = 0
    for tag in re.finditer(r"<div\b|</div>", body[m.start():]):
        depth += 1 if tag.group(0) == "<div" else -1
        if depth == 0:
            return m.start() + tag.end()
    return 0


def postprocess(raw: str, title: str) -> str:
    body = re.search(r"<body[^>]*>(.*)</body>", raw, re.S).group(1)
    # tex4ht prints the title block itself; the site template supplies it.
    # Drop it: keep from the abstract, or else from just after the title block.
    abstract = re.search(r'<div\s+class="abstract"', body)
    if abstract:
        body = body[abstract.start():]
    else:
        body = body[balanced_div_end(body, r'<div\s+class="maketitle"'):]
    for lig, plain in {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}.items():
        body = body.replace(lig, plain)
    body = re.sub(r"^\s*<!--l\. \d+-->", "", body, flags=re.M)

    # Pull each display equation out of its paragraph into an anchored block.
    def eqblock(m: re.Match) -> str:
        math = m.group(0)
        found = re.findall(r"\\label \{([^}]+)\}", math)
        ident = f' id="{found[0]}" data-label="{found[0]}"' if found else ""
        # Further labels (rows of align, gather, ...) anchor inside the same block.
        extra = "".join(f'<span class="lbl" id="{l}" data-label="{l}"></span>' for l in found[1:])
        if m.group(1).rstrip("*") in ("equation", "multline") and len(found) > 1:
            # One display, several labels (as LaTeX allows): MathJax takes one \label.
            for l in found[1:]:
                math = math.replace(f"\\label {{{l}}}", "", 1)
        # A staged empheq box: a hook for site CSS (.eqblock[data-frame]); class stays as is.
        frame = ' data-frame="box"' if "\\class {eqframe}" in math else ""
        return f'</p><div class="eqblock"{ident}{frame}>{extra}{math}</div><p class="cont">'

    envs = r"(?:equation|align|gather|multline|flalign|eqnarray)\*?"
    body = re.sub(r"\\begin \{(" + envs + r")\}.*?\\end \{\1\}", eqblock, body, flags=re.S)
    body = re.sub(r'<p class="(?:cont|noindent|indent)"\s*>\s*</p>', "", body)
    # Title footnotes (\\thanks, author email) belong to the stripped title block.
    # tex4ht writes them as <p class="indent"> or, inside <div class="footnotes">,
    # as a bare <p>; either way their back-link targets the removed title.
    body = re.sub(r'<p(?:\s+class="indent")?\s*>\s*<a\s+href="#kt-\d+"[^>]*>.*?</p>', "", body, flags=re.S)
    body = re.sub(r'<div class="footnotes">(?:\s|<p>|</p>|<!--.*?-->)*</div>', "", body)
    body = re.sub(r"\n\s*\n+", "\n", body)
    body = "\n".join(line.rstrip() for line in body.split("\n")).strip() + "\n"
    return body


def tabular_rules(body: str, css: str) -> str:
    """Carry booktabs rules from tex4ht's stylesheet into the tables.

    tex4ht writes \\toprule, \\midrule and \\bottomrule as `tr#TBL-t-r- {border-...}`
    rules in its own CSS, which the site does not use, and each \\cmidrule as a
    bordered cell in a row of its own. Mark each ruled row with a class (rt-/rb-
    for a rule above/below, heavy or light), replace every run of \\cmidrule rows
    with one row of trimmed rules, and drop the empty row tex4ht ends a table with."""
    rules: dict[str, list[tuple[str, float]]] = {}
    for m in re.finditer(r"\b(tr|td)#(TBL-[\d-]+)\s*\{\s*border-(top|bottom)\s*:\s*([\d.]+)em", css):
        rules.setdefault(m.group(2), []).append((m.group(3), float(m.group(4))))

    def table(m: re.Match) -> str:
        html = m.group(0)
        ncols = len(re.findall(r"<col\b", html))
        widths = [w for k, v in rules.items() if k.startswith(m.group(1) + "-") and k.endswith("-")
                  for _, w in v]
        heavy = max(widths, default=0)
        rows = list(re.finditer(r"<tr\b[^>]*>.*?</tr>", html, re.S))
        out, pos, cmid, last = [], 0, [], -1

        def flush() -> None:
            nonlocal cmid
            if cmid:
                cells, col = [], 1
                spans = dict(cmid)
                while col <= ncols:
                    if col in spans:
                        cells.append(f'<td colspan="{spans[col]}"><span class="cmid"></span></td>')
                        col += spans[col]
                    else:
                        cells.append("<td></td>")
                        col += 1
                out.append('<tr class="cmidrules">' + "".join(cells) + "</tr>")
                cmid = []

        def mark(text: str, classes: list[str]) -> str:
            if not classes:
                return text
            have = re.match(r'<tr\b[^>]*?\sclass="([^"]*)"', text)
            if have:
                return text.replace(have.group(0), have.group(0)[:-1] + " " + " ".join(classes) + '"', 1)
            return re.sub(r"^<tr\b", f'<tr class="{" ".join(classes)}"', text)

        for i, row in enumerate(rows):
            out.append(html[pos:row.start()])
            pos = row.end()
            text = row.group(0)
            rid = re.search(r'\bid="(TBL-[\d-]+)"', text)
            classes = [f"r{side[0]}-{'heavy' if w >= .8 * heavy else 'light'}"
                       for side, w in rules.get(rid.group(1) if rid else "", [])]
            empty = not re.sub(r"<[^>]+>|\s", "", text)
            if empty and "cmidrule" in text:
                for cell in re.finditer(r'<td\b([^>]*)\bid="TBL-\d+-\d+-(\d+)"[^>]*>(.*?)</td>', text, re.S):
                    if "cmidrule" in cell.group(3):
                        span = re.search(r'colspan="(\d+)"', cell.group(1))
                        cmid.append((int(cell.group(2)), int(span.group(1)) if span else 1))
                continue
            flush()
            if empty and i == len(rows) - 1:
                # tex4ht's closing empty row: a rule above it is the bottom rule of the row before.
                tops = ["rb-" + c[3:] for c in classes if c.startswith("rt-")]
                if last >= 0:
                    out[last] = mark(out[last], tops)
                continue
            last = len(out)
            out.append(mark(text, classes))
        flush()
        out.append(html[pos:])
        return "".join(out)

    return re.sub(r'<table id="(TBL-\d+)"[^>]*>.*?</table>', table, body, flags=re.S)


# htlatex's own driver line: load tex4ht with the given config, then read the file.
HTLATEX_PREFIX = '\\makeatletter\\def\\HCode{\\futurelet\\HCode\\HChar}\\def\\HChar{\\ifx"\\HCode\\def\\HCode"##1"{\\Link##1}\\expandafter\\HCode\\else\\expandafter\\Link\\fi}\\def\\Link#1.a.b.c.{\\g@addto@macro\\@documentclasshook{\\RequirePackage[#1,html]{tex4ht}}\\let\\HCode\\documentstyle\\def\\documentstyle{\\let\\documentstyle\\HCode\\expandafter\\def\\csname tex4ht\\endcsname{#1,html}\\def\\HCode####1{\\documentstyle[tex4ht,}\\@ifnextchar[{\\HCode}{\\documentstyle[tex4ht]}}}\\makeatother\\HCode '


def _column_spec(spec: str) -> list[str | None]:
    """Columns of a tabular preamble: the S[...] options of a siunitx column, else None."""
    cols: list[str | None] = []
    i = 0
    while i < len(spec):
        ch = spec[i]
        if ch in "@!><":                      # @{..}, !{..}, >{..}, <{..} carry no column
            depth, i = 0, i + 1
            while i < len(spec):
                depth += spec[i] == "{"
                depth -= spec[i] == "}"
                i += 1
                if depth == 0:
                    break
            continue
        if ch == "S":
            opts = ""
            if i + 1 < len(spec) and spec[i + 1] == "[":
                end = spec.index("]", i + 1)
                opts, i = spec[i + 2:end], end
            cols.append(opts)
        elif ch in "lcrpmbX":
            cols.append(None)
            if ch in "pmb" and i + 1 < len(spec) and spec[i + 1] == "{":
                i = spec.index("}", i)
        i += 1
    return cols


def siunitx_columns_for_tex4ht(stage: Path, names: list[str]) -> None:
    """Replace siunitx S columns by r columns, wrapping their numbers in \\num[options].

    tex4ht cannot typeset S columns whose rows come from a macro (generated
    tables). The PDF's rounding and exponent options are kept per cell.
    """
    texts = {n: (stage / f"{n}.tex").read_text() for n in names if (stage / f"{n}.tex").is_file()}
    table = re.compile(r"\\begin\{tabular\}\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}(.*?)\\end\{tabular\}", re.S)
    rows_of: dict[str, list] = {}
    for name, text in texts.items():
        def fix(m: re.Match, name: str = name) -> str:
            cols = _column_spec(m.group(1))
            if not any(c is not None for c in cols):
                return m.group(0)
            for macro in re.findall(r"\\([A-Za-z]+Rows)\b", m.group(2)):
                rows_of[macro] = cols
            spec = re.sub(r"S(\[[^\]]*\])?", "r", m.group(1))
            return "\\begin{tabular}{" + spec + "}" + m.group(2) + "\\end{tabular}"
        texts[name] = table.sub(fix, text)
    number = re.compile(r"^\s*[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*$")
    for name, text in texts.items():
        for macro, cols in rows_of.items():
            start = text.find("\\providecommand{\\" + macro + "}{")
            if start < 0:
                continue
            body_start = text.index("{", text.index("}", start) + 1) + 1
            body_end = text.index("\n}", body_start)
            lines = text[body_start:body_end].split("\n")
            out = []
            for line in lines:
                cells = line.rstrip().removesuffix("\\\\").split("&")
                if len(cells) == len(cols):
                    cells = [f"\\num[{o}]{{{c.strip()}}}" if o is not None and number.match(c) else c
                             for c, o in zip(cells, cols)]
                    line = " & ".join(c.strip() for c in cells) + " \\\\"
                out.append(line)
            text = text[:body_start] + "\n".join(out) + text[body_end:]
        (stage / f"{name}.tex").write_text(text)


def htlatex(stage: Path, passes: int) -> subprocess.CompletedProcess:
    """What htlatex does (LaTeX passes, then tex4ht and t4ht), with a choice of pass count.

    One pass is enough when the stage still holds the previous run's cross-reference files."""
    driver = HTLATEX_PREFIX + "html.cfg.a.b.c.\\input main.tex"
    out = ""
    for _ in range(passes):
        run = subprocess.run(["latex", "-interaction=nonstopmode", driver], cwd=stage,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)
        out += run.stdout
    for cmd in (["tex4ht", "-f/main.tex", "-cunihtf", "-utf8"], ["t4ht", "-f/main.tex"]):
        run = subprocess.run(cmd, cwd=stage, capture_output=True, text=True)
        out += run.stdout
    return subprocess.CompletedProcess(["htlatex"], 0, out, "")


def main() -> int:
    global OUT
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--output", default=str(OUT),
                    help="directory for body.html, meta.json, fig/ and main.pdf "
                         "(default site/manuscript; the watcher uses a preview directory)")
    ap.add_argument("--stage", help="keep the tex4ht working directory here between runs (the watcher "
                    "uses this so a quick run can reuse the previous cross-references)")
    ap.add_argument("--passes", type=int, default=3, choices=(1, 2, 3),
                    help="LaTeX passes before tex4ht (default 3, as htlatex; the watcher uses 1 once "
                         "a staged run exists)")
    ap.add_argument("--timings", action="store_true", help="print how long each step took")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="exit 0 even when the render has TeX errors or lost labelled content "
                         "(still recorded in meta.json; for callers that grade renders themselves)")
    args = ap.parse_args()
    OUT = Path(args.output).resolve()
    import time
    clock = [time.monotonic()]

    def lap(what: str) -> None:
        now = time.monotonic()
        if args.timings:
            print(f"  {what}: {now - clock[0]:.1f} s", file=sys.stderr)
        clock[0] = now
    for need in (AUX, BBL):
        if not need.exists():
            print(f"missing {need.relative_to(ROOT)}; build the PDF first", file=sys.stderr)
            return 1
    main_tex = (ROOT / CONFIG["main_tex"]).read_text()
    labels = aux_labels()
    sections = active_sections(main_tex)
    title_tex = re.search(r"\\title\{([^}]*)\}", main_tex).group(1)
    title = title_text(title_tex)
    authors, affiliations = authors_and_affiliations(main_tex)
    author = ", ".join(a["name"] for a in authors)
    abstract_tex = ""

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "fig").mkdir(exist_ok=True)
    figures: list = []
    expected: set[str] = set()   # labels the staged sections define and the PDF numbered
    # The line-break capture reads only the PDF build, so it runs while tex4ht works.
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    pending_capture = None
    if CONFIG["exact_line_breaks"]:
        import texbreaks
        pending_capture = pool.submit(texbreaks.capture, ROOT, CONFIG["main_tex"], BUILD,
                                      CONFIG["pdf_engine"])
    with (contextlib.nullcontext(args.stage) if args.stage else tempfile.TemporaryDirectory()) as tmp:
        stage = Path(tmp)
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "fig").mkdir(exist_ok=True)
        (stage / "sections").mkdir(exist_ok=True)
        if (stage / "main.html").exists():
            (stage / "main.html").unlink()
        if (ROOT / CONFIG["macros_tex"]).exists():
            (stage / f"{MACROS}.tex").parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / CONFIG["macros_tex"], stage / f"{MACROS}.tex")
        shutil.copy(BBL, stage / "main.bbl")
        for name in sections:
            text = (ROOT / f"{name}.tex").read_text()
            (stage / f"{name}.tex").parent.mkdir(parents=True, exist_ok=True)
            staged = prepare_source(text, labels, stage, figures)
            (stage / f"{name}.tex").write_text(staged)
            expected |= anchored_labels(staged, labels)
        eqnums = "".join(
            f"\\expandafter\\def\\csname eqnum@{k}\\endcsname{{{v}}}\n"
            for k, v in labels.items() if k.startswith(PREFIX)
        )
        (stage / "eqnums.tex").write_text(eqnums)
        wrapper = expand_input_macros(main_tex)
        for line in CONFIG["html_drop_preamble_lines"]:
            wrapper = wrapper.replace(line + "\n", "")
        inject = ("\\input{eqnums}\n"
                  "\\DeclareRobustCommand{\\eqref}[1]{\\HCode{<a class=\"eqref\" href=\"\\##1\">}"
                  "(\\csname eqnum@#1\\endcsname)\\HCode{</a>}}\n")
        macros_input = f"\\input{{{MACROS}}}"
        if macros_input in wrapper:   # after the macros, so \eqref is not redefined again
            wrapper = wrapper.replace(macros_input, macros_input + "\n" + inject, 1)
        else:
            wrapper = wrapper.replace("\\begin{document}", inject + "\\begin{document}", 1)
        (stage / "main.tex").write_text(wrapper)
        (stage / "html.cfg").write_text(CFG)
        siunitx_columns_for_tex4ht(stage, sections)
        lap("staged sources")
        log = htlatex(stage, args.passes)
        lap(f"tex4ht ({args.passes} LaTeX pass{'es' if args.passes > 1 else ''})")
        html_file = stage / "main.html"
        if not html_file.exists():
            print(log.stdout[-4000:], file=sys.stderr)
            return 1
        errors = re.findall(r"^! .*", (stage / "main.log").read_text(errors="replace"), re.M)
        body = postprocess(html_file.read_text(errors="replace"), title)
        css_file = stage / "main.css"
        body = tabular_rules(body, css_file.read_text(errors="replace") if css_file.exists() else "")
        unresolved = body.count("??")
        body = mark_citations(body)
        body, doi_links = link_dois(body, bib_dois((ROOT / CONFIG["bib"]).read_text() if (ROOT / CONFIG["bib"]).exists() else ""))

    line_breaks = None
    if pending_capture is not None:
        paragraphs, check = pending_capture.result()
        lap("line-break capture (beyond tex4ht)")
        body, stats, typography = texbreaks.apply(body, paragraphs)
        line_breaks = {"check_against_pdf": check, **stats, "typography": typography}

    missing = missing_anchors(body, expected)
    (OUT / "body.html").write_text(body)
    shutil.copy2(BUILD / f"{MAIN}.pdf", OUT / "main.pdf")
    defs = manuscript_defs()
    meta = {
        "title": title,
        "title_tex": title_tex,
        "author": author,
        "authors": authors,
        "affiliations": affiliations,
        "doi_links": doi_links,
        "sections": sections,
        "labels": labels,
        "figures": figures,
        "macros": mathjax_macros(defs),
        "source_sha256": hashlib.sha256(
            "".join((ROOT / f"{s}.tex").read_text() for s in sections).encode()
        ).hexdigest(),
        "tex_errors": errors,
        "unresolved_references": unresolved,
        "missing_labels": missing,
        "complete": not errors and not missing,
        "line_breaks": line_breaks,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    nblocks = body.count('class="eqblock"')
    print(f"wrote {OUT}: {len(body)} bytes, {len(figures)} figures, "
          f"{nblocks} equation blocks, {len(errors)} TeX errors, "
          f"{unresolved} unresolved references, {doi_links} DOI links")
    if line_breaks:
        chk = line_breaks["check_against_pdf"]
        same = ("identical to the published PDF" if chk.get("identical") else
                f"{chk.get('differing_lines', '?')} lines differ from the published PDF"
                if chk.get("compared") else "not compared with the PDF (pdftotext missing)")
        print(f"line breaks: {line_breaks['paragraphs']} of {line_breaks['body_paragraphs_in_html']} "
              f"body paragraphs set line for line ({line_breaks['lines']} lines); capture {same}; "
              f"left to reflow: {line_breaks['skipped']}")
        if chk.get("compared") and not chk.get("identical"):
            print("warning: the capture run does not reproduce the published PDF; rebuild the PDF "
                  "from the same sources first", file=sys.stderr)
    if errors or missing:
        # A TeX error in the tex4ht run can drop everything after it; never report that as done.
        print(f"render_manuscript: INCOMPLETE render: {len(errors)} TeX errors"
              + (f" (first: {errors[0]})" if errors else "")
              + (f"; {len(missing)} labelled items of the PDF missing from the HTML: "
                 + ", ".join(missing[:8]) + (" ..." if len(missing) > 8 else "") if missing else "")
              + f"; see {(Path(args.stage) / 'main.log') if args.stage else 'the tex4ht log (rerun with --stage)'}",
              file=sys.stderr)
        return 0 if args.allow_incomplete else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
