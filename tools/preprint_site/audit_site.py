#!/usr/bin/env python3
"""Check that a paper's companion site has every feature the shared skill promises.

Every paper gets the same site: the same checks run against each one, so two
papers set up with the preprint-companion-site skill differ only in their data.
Run from the paper repository root after rendering the manuscript:

    python3 .agent/shared/tools/preprint_site/audit_site.py

Each line is `ok`, `FAIL` (the feature is missing or wrong) or `warn` (local
convenience, or a check that needs the author). Exit status 1 if any FAIL.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from siteconfig import CONFIG, ROOT, SITE, TOOLS  # noqa: E402

SKIP_DIRS = {".git", ".agent", ".agent-runtime", "node_modules", "build", "__pycache__",
             ".agents", ".claude", ".codex", ".github", ".opencode", "site"}

results: list[tuple[str, str, str]] = []


def report(status: str, feature: str, detail: str = "") -> None:
    results.append((status, feature, detail))


def aux_labels() -> dict[str, str]:
    aux = ROOT / CONFIG["build_dir"] / f"{Path(CONFIG['main_tex']).stem}.aux"
    if not aux.is_file():
        return {}
    return {m.group(1): m.group(2) for m in
            re.finditer(r"\\newlabel\{([^}@]+)\}\{\{([^}]*)\}", aux.read_text(errors="replace"))}


def tracked_python() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.split()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    # Frozen review snapshots are records, not checks of the current manuscript.
    return [ROOT / f for f in out if not (set(Path(f).parts) & SKIP_DIRS)
            and "snapshot" not in Path(f).parts and not f.startswith("reviews/")]


def check_config() -> None:
    if CONFIG.get("exact_line_breaks"):
        report("ok", "PDF line breaks", "exact_line_breaks is on")
    elif CONFIG.get("pdf_engine", "lualatex") == "lualatex":
        report("FAIL", "PDF line breaks", 'set "exact_line_breaks": true in site/site.json')
    else:
        report("warn", "PDF line breaks", "needs a LuaLaTeX build; this paper uses "
               f"{CONFIG.get('pdf_engine')}")
    if not CONFIG.get("repository"):
        report("FAIL", "repository link", "site.json has no repository URL")
    if not CONFIG["code"].get("dirs"):
        report("FAIL", "code notes", "site.json code.dirs is empty")
    goal = ROOT / "SITE_GOAL.md"
    report("ok" if goal.is_file() else "FAIL", "SITE_GOAL.md",
           "" if goal.is_file() else "write the site's goal and per-example status")


def check_pages() -> None:
    wf = ROOT / ".github" / "workflows" / "pages.yml"
    text = wf.read_text() if wf.is_file() else ""
    if "research-site.yml" not in text or "preprint_site/build_site.py" not in text:
        report("FAIL", "deployment", ".github/workflows/pages.yml must call research-site.yml "
               "with the shared preprint_site/build_site.py")
        return
    pin = re.search(r"research-site\.yml@([0-9a-f]{40})", text)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=TOOLS, capture_output=True, text=True).stdout.strip()
    if pin and head and pin.group(1) != head:
        report("warn", "deployment", f"pages.yml uses research-site.yml@{pin.group(1)[:7]}, "
               f"the core pin is {head[:7]}")
    else:
        report("ok", "deployment", "pages.yml builds with the shared builder")


TITLE_BLOCK = TOOLS.parent.parent / "templates" / "paper" / "title-block.tex"


def check_title_block(meta: dict) -> None:
    """Every paper carries the canonical authors and affiliations (templates/paper/title-block.tex)."""
    authors, affils = meta.get("authors") or [], meta.get("affiliations") or {}
    if not authors or not affils or not all(a.get("affiliations") for a in authors):
        report("FAIL", "title block", "authors without affiliations; use authblk \\author[..]/\\affil[..] "
               "from .agent/shared/templates/paper/title-block.tex")
        return
    if not TITLE_BLOCK.is_file():
        report("ok", "title block", f"{len(authors)} author(s), {len(affils)} affiliation(s)")
        return

    def norm(s: str) -> str:
        s = re.sub(r"\\&", "&", s)
        return re.sub(r"\s+", " ", re.sub(r"[{}\\]", "", s)).strip()
    want = [norm(m.group(1)) for m in re.finditer(r"\\affil(?:\[[^\]]*\])?\{(.*)\}\s*$",
                                                   TITLE_BLOCK.read_text(), re.M)]
    have = {norm(v) for v in affils.values()}
    missing = [w for w in want if w not in have]
    if missing:
        report("FAIL", "title block", f"{len(missing)} canonical affiliation(s) missing, e.g. {missing[0]!r}")
    else:
        report("ok", "title block", f"{len(authors)} author(s), canonical affiliations present")


def check_macros(meta: dict, body: str) -> None:
    """Every paper macro used in the HTML's math is defined for MathJax (meta.json macros)."""
    from texmacros import manuscript_defs, mathjax_macros
    defined = set(mathjax_macros(manuscript_defs()))
    known = set(meta.get("macros") or {})
    used = set(re.findall(r"\\([A-Za-z]+)", " ".join(
        re.findall(r"\\\(.*?\\\)|\\\[.*?\\\]|\\begin\{(?:equation|align|gather|multline)\*?\}.*?"
                   r"\\end\{(?:equation|align|gather|multline)\*?\}", body, re.S))))
    from texmacros import mathjax_macros as _mm
    main = ROOT / CONFIG["main_tex"]
    preamble = main.read_text(errors="replace").split("\\begin{document}", 1)[0] if main.is_file() else ""
    in_main = sorted(set(_mm(re.sub(r"(?<!\\)%.*", "", preamble))) - {"bm"})
    if in_main:
        report("FAIL", "macro file", f"notation macros defined in {CONFIG['main_tex']} "
               f"(\\{', \\'.join(in_main[:5])}); move them to {CONFIG['macros_tex']} and \\input it")
    else:
        report("ok", "macro file", f"notation macros live in {CONFIG['macros_tex']}")
    missing = sorted((defined - known) & used)
    if missing:
        report("FAIL", "math macros", f"{len(missing)} paper macro(s) used in math but not given to MathJax, "
               f"e.g. \\{missing[0]}; re-render with the current render_manuscript.py")
    else:
        report("ok", "math macros", f"{len(defined)} paper macro(s) defined for MathJax")


def check_manuscript(labels: dict[str, str]) -> None:
    meta_file, body_file = SITE / "manuscript" / "meta.json", SITE / "manuscript" / "body.html"
    if not meta_file.is_file() or not body_file.is_file():
        report("FAIL", "manuscript", "site/manuscript is missing; run render_manuscript.py")
        return
    meta, body = json.loads(meta_file.read_text()), body_file.read_text()
    check_title_block(meta)
    check_macros(meta, body)
    errors = meta.get("tex_errors")
    errors = len(errors) if isinstance(errors, list) else errors or 0
    if errors or meta.get("unresolved_references"):
        report("FAIL", "manuscript", f"{errors} TeX errors, {meta.get('unresolved_references')} unresolved")
    else:
        report("ok", "manuscript", "0 TeX errors, 0 unresolved references")
    stale = [k for k, v in labels.items() if k.startswith(CONFIG["equation_label_prefix"])
             and meta.get("labels", {}).get(k) != v]
    if stale:
        report("FAIL", "equation numbers", f"{len(stale)} labels differ from the PDF build "
               f"(e.g. {stale[0]}); re-render after the PDF build")
    else:
        report("ok", "equation numbers", "identical to the PDF build")
    if CONFIG.get("exact_line_breaks"):
        lb = meta.get("line_breaks") or {}
        check = lb.get("check_against_pdf") or {}
        if not check.get("identical"):
            report("FAIL", "PDF line breaks", f"capture not identical to the PDF: {check!r}")
        else:
            report("ok", "PDF line breaks", f"{lb.get('paragraphs')} of {lb.get('body_paragraphs_in_html')} paragraphs "
                   f"set line for line; capture identical ({check.get('lines')} lines)")
    # Citations: every bibliography link sits in a .cite group, every DOI is a doi link.
    bib_links = len(re.findall(r'href="#X', body))
    in_cite = links_in_cite(body)
    if bib_links and in_cite < bib_links:
        report("FAIL", "citation popups", f"{bib_links - in_cite} of {bib_links} citation links "
               "outside <span class=\"cite\">")
    elif bib_links:
        report("ok", "citation popups", f"{bib_links} citation links")
    items = body.count('class="bibitem"')
    dois = body.count('class="doi"')
    bare = len(re.findall(r'<a\s+href="https?://(?:dx\.)?doi\.org/', body))
    if bare:
        report("FAIL", "DOI links", f"{bare} DOI links not normalized to class=\"doi\"")
    elif items:
        report("ok" if dois else "warn", "DOI links", f"{dois} of {items} bibliography entries")


def check_anchors(labels: dict[str, str]) -> None:
    data = SITE / "data" / "equation-anchors.json"
    if not data.is_file():
        report("FAIL", "code notes", "site/data/equation-anchors.json is missing")
        return
    run = subprocess.run([sys.executable, str(TOOLS / "refresh_anchors.py"), "--check"], cwd=ROOT,
                         capture_output=True, text=True)
    if run.returncode:
        report("FAIL", "code notes", "refresh_anchors.py --check: " + (run.stdout + run.stderr).strip()[-300:])
    entries = {e["label"]: e for e in json.loads(data.read_text())["equations"]}
    numbered = [k for k in labels if k.startswith(CONFIG["equation_label_prefix"])]
    unmapped = [k for k in numbered if k not in entries]
    implemented = sum(1 for e in entries.values() if e.get("implementations"))
    if unmapped:
        report("FAIL", "code notes", f"{len(unmapped)} numbered equations with no entry "
               f"(e.g. {unmapped[0]}); map them or give implementations [] with a note")
    elif not implemented:
        report("FAIL", "code notes", "no equation is mapped to code")
    elif not run.returncode:
        report("ok", "code notes", f"{implemented} of {len(numbered)} equations implemented, "
               "the rest explained")
    weak = sum(1 for e in entries.values() for i in e.get("implementations", [])
               if i.get("confidence") in ("medium", "low"))
    if weak:
        report("warn", "code notes", f"{weak} medium/low-confidence anchors await the author's review")


def check_derivations(labels: dict[str, str]) -> None:
    data = SITE / "data" / "derivation-checks.json"
    sympy = [p for p in tracked_python()
             if re.search(r"^\s*(?:import sympy|from sympy)", p.read_text(errors="replace"), re.M)]
    if not data.is_file():
        report("FAIL" if sympy else "warn", "SymPy notes",
               f"site/data/derivation-checks.json is missing; {len(sympy)} SymPy scripts in the repository")
        return
    spec = json.loads(data.read_text())
    scripts = spec["scripts"]
    # Scripts that check no current equation are excluded explicitly, with a reason.
    excluded = {(ROOT / e["script"]).resolve() for e in spec.get("excluded", []) if e.get("reason")}
    listed = {(ROOT / s["script"]).resolve() for s in scripts} | excluded
    missing = [s["script"] for s in scripts if not (ROOT / s["script"]).is_file()]
    bad_labels = sorted({lab for s in scripts for c in s["checks"] for lab in c["labels"]
                         if labels and lab not in labels})
    unlisted = [str(p.relative_to(ROOT)) for p in sympy if p.resolve() not in listed]
    if missing or bad_labels:
        report("FAIL", "SymPy notes", f"missing scripts {missing}, unknown labels {bad_labels}")
    elif not scripts:
        report("FAIL", "SymPy notes", "no symbolic derivation check is listed; write SymPy checks of the "
               "paper's derivations and list them in site/data/derivation-checks.json")
    else:
        n = sum(len(s["checks"]) for s in scripts)
        report("ok", "SymPy notes", f"{len(scripts)} scripts, {n} checks")
    if unlisted:
        report("FAIL", "SymPy notes", f"{len(unlisted)} SymPy scripts not listed (list them, or add them to "
               "\"excluded\" with a reason): " + ", ".join(unlisted[:6]) + (" ..." if len(unlisted) > 6 else ""))


def links_in_cite(body: str) -> int:
    """Count bibliography links inside ``.cite`` groups, whose spans may be nested.

    A citation in italics has font spans inside its group, so the group does not
    end at the first ``</span>``.
    """
    count, stack = 0, []
    for tag in re.finditer(r'<span\b[^>]*>|</span>|href="#X', body):
        text = tag.group(0)
        if text == "</span>":
            if stack:
                stack.pop()
        elif text.startswith("<span"):
            stack.append(bool(stack and stack[-1]) or 'class="cite"' in text)
        elif stack and stack[-1]:
            count += 1
    return count


def check_examples(labels: dict[str, str]) -> None:
    root = ROOT / CONFIG["examples_dir"]
    specs = sorted(root.glob("*/example.json"))
    covered: set[str] = set()
    problems = []
    for spec in specs:
        ex = json.loads(spec.read_text())
        covered.update(ex.get("labels", []))
        if not (spec.parent / "README.md").is_file():
            problems.append(f"{spec.parent.name}: no README.md")
        problems += [f"{spec.parent.name}: missing {f['path']}" for f in ex.get("files", [])
                     if not (ROOT / f["path"]).exists()]
        if ex.get("status") not in ("complete", "running", "pending"):
            problems.append(f"{spec.parent.name}: status {ex.get('status')!r}")
    floats = [k for k in labels if k.startswith(("fig:", "tab:"))]
    uncovered = [k for k in floats if k not in covered]
    if not (root / "SETUP.md").is_file() and specs:
        problems.append("no SETUP.md")
    if problems or uncovered:
        report("FAIL", "RUN notes", "; ".join(problems + [f"no example for {k}" for k in uncovered])[:600])
    else:
        report("ok", "RUN notes", f"{len(specs)} examples cover all {len(floats)} figures and tables")
    pending = [json.loads(s.read_text())["id"] for s in specs
               if json.loads(s.read_text()).get("status") != "complete"]
    if pending:
        report("warn", "RUN notes", "not yet complete: " + ", ".join(pending))


def check_figures() -> None:
    texfig = TOOLS.parent / "figures" / "texfig.py"
    run = subprocess.run([sys.executable, str(texfig), "--audit"], cwd=ROOT, capture_output=True, text=True)
    lines = [l for l in run.stdout.splitlines() if l and not l.startswith("ok")]
    if run.returncode:
        report("FAIL", "PGF figures", "; ".join(lines)[:600])
    else:
        report("ok", "PGF figures", lines[-1] if lines else "all conform")


def check_local() -> None:
    config = ROOT / "opencode.json"
    try:
        listed = ".agent/shared/skills" in json.loads(config.read_text()).get("skills", [])
    except (OSError, ValueError, AttributeError):
        listed = False
    report("ok" if listed else "warn", "OpenCode config (local)",
           "" if listed else "run .agent/shared/tools/sync_agent_workflows.py to write opencode.json")


def main() -> int:
    labels = aux_labels()
    if not labels:
        report("FAIL", "PDF build", f"no labels in {CONFIG['build_dir']}; build the PDF first")
    check_config()
    check_pages()
    check_manuscript(labels)
    check_anchors(labels)
    check_derivations(labels)
    check_examples(labels)
    check_figures()
    check_local()
    width = max(len(f) for _, f, _ in results)
    for status, feature, detail in results:
        print(f"{status:<5} {feature:<{width}}  {detail}")
    failed = sum(s == "FAIL" for s, _, _ in results)
    print(f"{failed} failing feature(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
