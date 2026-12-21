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
              always produced
  3. shadow   a shadow paper root (DIR/root) whose main file inputs the diff body, so
              render_manuscript.py renders it through the same tex4ht pipeline. \\DIFadd,
              \\DIFdel and the DIF*begin/end markers become <span class="diffadd|diffdel">
              and empty marker spans; preview.js colours whole changed blocks between
              markers (math included)
  4. pdf      optional (--pdf): typeset the marked copy for download as diff.pdf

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
\makeatother
"""

# The same commands for MathJax, when latexdiff marks up inside a formula.
MATHJAX_DIF = {   # colour comes from the page (preview.css), which marks whole changed formulas
    "DIFadd": ["{#1}", 1], "DIFdel": ["{#1}", 1], "DIFaddFL": ["{#1}", 1], "DIFdelFL": ["{#1}", 1],
    "DIFaddbegin": "", "DIFaddend": "", "DIFdelbegin": "", "DIFdelend": "",
    "DIFaddbeginFL": "", "DIFaddendFL": "", "DIFdelbeginFL": "", "DIFdelendFL": "",
    "DIFmodbegin": "", "DIFmodend": "",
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
            "deleted": len(re.findall(r"\\DIFdelbegin\b", body))}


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
                        "--stage", str(stage), "--passes", "2"], cwd=shadow, env=env,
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
    work.write_text(diff_tex)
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
                   r'|<span class="difmark" data-dif="(add|del)-(begin|end)"></span>')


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
    marks = list(re.finditer(r'data-dif="(add|del)-(begin|end)" data-hunk="(\d+)"', "".join(out)))
    joined = "".join(out)
    starts = {}
    for mk in marks:
        n = int(mk.group(3))
        if mk.group(2) == "begin":
            starts[n] = mk.end()
        elif n in starts:
            t = re.sub(r"<[^>]+>", " ", joined[starts[n]:mk.start()])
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


def draft_sidecar(matrix: dict, letter: str = "") -> dict:
    """A first sidecar from a response matrix: points with id, concern, response and labels."""
    pts = []
    for p in matrix.get("points", []):
        pid = str(p.get("id", ""))
        m = re.match(r"([A-Za-z]+)\s*(\d+)", pid)
        pts.append({"id": pid, "reviewer": f"Reviewer {m.group(1)}" if m else "",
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
    if annotations:
        try:
            res = resolve(hunks, load_sidecar(annotations))
            (out / "annotations.json").write_text(json.dumps(res, indent=1) + "\n")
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
    args = ap.parse_args()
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
