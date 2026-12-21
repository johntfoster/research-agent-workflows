#!/usr/bin/env python3
"""Assemble the companion website (standard library only; runs in CI).

Inputs (all tracked):
  site/manuscript/            pre-rendered manuscript (render_manuscript.py)
  site/data/equation-anchors.json   equation label -> implementing source lines
  examples/<id>/example.json  reproduction recipe for each verified example
  examples/<id>/README.md     human instructions for that example
  site/site.json              per-repository settings (code directories, repository, text)
  site/data/derivation-checks.json  symbolic derivation checks for margin notes
  <code dirs>                 implementation sources shown in the code viewer
  <tools>/static/              shared CSS, JS and vendored libraries
  site/static/                optional paper overlay copied over the shared assets

Output: the configured output directory (default .agent-runtime/site/) or
--output DIR, ready for GitHub Pages. Run from the paper repository root:

    python3 .agent/shared/tools/preprint_site/build_site.py
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from siteconfig import CONFIG, ROOT, SITE, STATIC  # noqa: E402

REPOSITORY = CONFIG["repository"]
HAS_EXAMPLES = any((ROOT / CONFIG["examples_dir"]).glob("*/example.json"))
CODE = CONFIG["code"]

LANG = {".C": "cpp", ".h": "cpp", ".cpp": "cpp", ".py": "python", ".i": "ini",
        ".sh": "bash", ".md": "markdown", ".json": "json", ".yml": "yaml",
        ".yaml": "yaml", ".tex": "latex", ".csv": "plaintext", ".txt": "plaintext"}


def revision() -> str:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "main"


def tracked(path: str) -> bool:
    try:
        out = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT, capture_output=True)
        return out.returncode != 0
    except OSError:
        return True


def page(title: str, body: str, *, base: str, current: str = "", extra_head: str = "",
         attrs: str = "", scripts: str = "") -> str:
    nav = [("index.html", "Manuscript")]
    if HAS_EXAMPLES:
        nav.append(("reproduce/index.html", "Reproduce"))
    nav += [("code/viewer.html", "Code"), ("manuscript/main.pdf", "PDF")]
    cur = ' class="current"'
    links = "".join(
        f'<a href="{base}/{href}"{cur if label == current else ""}>{label}</a>'
        for href, label in nav)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="{base}/static/style.css">
<link rel="stylesheet" href="{base}/static/vendor/hljs-github.min.css">
{extra_head}</head>
<body data-base="{base}" {attrs}>
<nav class="sitebar"><a class="brand" href="{base}/index.html">{html.escape(CONFIG["brand"])}</a>{links}
<a href="{REPOSITORY}">GitHub</a></nav>
{body}
{scripts}
</body></html>
"""


def byline(meta: dict) -> str:
    """Author names with superscript affiliation numbers, from the LaTeX \\author list."""
    authors = meta.get("authors") or [{"name": meta["author"], "affiliations": []}]
    parts = []
    for a in authors:
        name = html.escape(a["name"])
        if a.get("email"):
            name = f'<a href="mailto:{html.escape(a["email"])}">{name}</a>'
        sup = ",".join(a.get("affiliations", []))
        parts.append(name + (f"<sup>{sup}</sup>" if sup else ""))
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


def affiliation_list(meta: dict) -> str:
    affils = meta.get("affiliations") or {}
    if not affils:
        return ""
    items = "".join(f"<li><sup>{html.escape(k)}</sup>{html.escape(v)}</li>" for k, v in affils.items())
    return f'<ol class="affiliations">{items}</ol>'


def load_anchors(meta: dict) -> list[dict]:
    raw = json.loads((SITE / "data" / "equation-anchors.json").read_text())
    equations = raw["equations"] if isinstance(raw, dict) else raw
    labels = meta["labels"]
    out = []
    for eq in equations:
        eq = dict(eq)
        eq["number"] = labels.get(eq["label"])
        eq["implementations"] = [i for i in eq.get("implementations", [])
                                 if i.get("line") and (ROOT / i["file"]).exists()]
        out.append(eq)
    return out


def load_derivations(meta: dict) -> list[dict]:
    """Flatten the derivation-check list, locating each check's line by its anchor text."""
    path = SITE / "data" / "derivation-checks.json"
    if not path.exists():
        return []
    checks, errors = [], []
    for spec in json.loads(path.read_text())["scripts"]:
        src = ROOT / spec["script"]
        if not src.is_file():
            errors.append(f"missing derivation script {spec['script']}")
            continue
        lines = src.read_text().splitlines()
        for c in spec["checks"]:
            hits = [i + 1 for i, text in enumerate(lines) if c["anchor_text"] in text]
            if len(hits) != 1:
                errors.append(f"{spec['script']}: anchor {c['anchor_text']!r} found {len(hits)} times")
                continue
            for label in c["labels"]:
                if label not in meta["labels"]:
                    errors.append(f"{spec['script']}: label {label} is not in the manuscript")
            checks.append({"script": spec["script"], "title": spec["title"], "run": spec.get("run", ""),
                           "name": c["name"], "statement": c["statement"], "labels": c["labels"],
                           "confidence": c.get("confidence", ""), "line": hits[0]})
    if errors:
        sys.exit("derivation checks:\n  " + "\n  ".join(errors))
    return checks


def load_examples() -> list[dict]:
    examples = []
    for spec in sorted((ROOT / CONFIG["examples_dir"]).glob("*/example.json")):
        ex = json.loads(spec.read_text())
        ex["dir"] = str(spec.parent.relative_to(ROOT))
        files = [{"path": f"{ex['dir']}/README.md", "role": "instructions"}]
        files += ex.get("files", [])
        ex["files"] = [f for f in files if (ROOT / f["path"]).exists()]
        ex["missing"] = [f["path"] for f in files if not (ROOT / f["path"]).exists()]
        examples.append(ex)
    examples.sort(key=lambda e: e.get("order", 99))
    return examples


def publish_file(rel: str, out: Path, group: str, catalog: dict) -> None:
    src = ROOT / rel
    if rel in catalog or not src.is_file():
        return
    dest = out / "code" / "files" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    catalog[rel] = {"path": rel, "group": group, "language": LANG.get(src.suffix, "plaintext"),
                    "lines": src.read_text(errors="replace").count("\n") + 1}


def legend(anchors: list[dict], derivations: list[dict]) -> str:
    """Banner sentence naming only the margin-note kinds this site has."""
    parts = []
    if any(a["implementations"] for a in anchors):
        parts.append(f"<b>{html.escape(CODE['label'])}</b> open {CODE['description']}")
    if derivations:
        parts.append("<b>SymPy</b> open the symbolic check of a derivation")
    if HAS_EXAMPLES:
        parts.append("<b>RUN</b> open the complete recipe that regenerates a figure or table")
    if not parts:
        return ""
    return " Margin notes marked " + ";\nnotes marked ".join(parts) + "."


MANUSCRIPT_BODY = """<div class="page">
<div class="status-banner">Working preprint, rendered from the LaTeX source at revision
<a href="{repo}/tree/{rev}"><code>{rev_short}</code></a>.{legend}</div>
<article>
<header class="paper-head"><h1>{title}</h1><p class="byline">{author}</p>{affiliations}
<p class="links"><a href="manuscript/main.pdf">PDF</a>{reproduce_link}
<a href="{repo}">Source repository</a></p></header>
{body}
</article></div>
<aside class="inspector" aria-label="Inspector">
<header><span class="title"></span><a class="newtab" target="_blank" rel="noopener">Open full page</a>
<button class="close" title="Close (Esc)">Close</button></header>
<div class="tabs"></div><div class="role"></div>
<iframe title="Inspector content"></iframe></aside>"""


REVIEW_ONLY = ("diff.pdf", "annotations.json", "review.json")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default=str(ROOT / CONFIG["output"]))
    ap.add_argument("--local-review", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--manuscript", default=str(SITE / "manuscript"),
                    help="rendered manuscript directory (default site/manuscript)")
    args = ap.parse_args()
    out = Path(args.output)
    manuscript = Path(args.manuscript)
    # The public site shows only the clean manuscript: review material (the marked copy,
    # its PDF, change explanations) exists only in the local preview (watch.py --local-review).
    if not args.local_review:
        leaks = [n for n in REVIEW_ONLY if (manuscript / n).exists()]
        meta_text = (manuscript / "meta.json").read_text() if (manuscript / "meta.json").exists() else ""
        body_text = (manuscript / "body.html").read_text() if (manuscript / "body.html").exists() else ""
        if leaks or '"review"' in meta_text or 'class="difmark"' in body_text or 'class="diffadd"' in body_text:
            sys.exit(f"build_site: {manuscript} is a marked review copy; the public site is built "
                     "from the clean manuscript only")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    rev = revision()
    meta = json.loads((manuscript / "meta.json").read_text())
    anchors = load_anchors(meta)
    examples = load_examples()
    derivations = load_derivations(meta)

    shutil.copytree(STATIC, out / "static")
    if (SITE / "static").is_dir():   # paper-specific overlay (extra CSS, assets)
        shutil.copytree(SITE / "static", out / "static", dirs_exist_ok=True)
    shutil.copytree(manuscript, out / "manuscript",
                    ignore=None if args.local_review else shutil.ignore_patterns(*REVIEW_ONLY))
    (out / "data").mkdir()
    (out / ".nojekyll").write_text("")

    # Source files: the whole app, then every file each example needs.
    catalog: dict[str, dict] = {}
    for d in CODE["dirs"]:
        for src in sorted((ROOT / d).rglob("*")):
            rel = str(src.relative_to(ROOT))
            if (src.suffix in CODE["suffixes"] and not any(x in rel for x in CODE["exclude"])
                    and tracked(rel)):
                publish_file(rel, out, CODE["name"], catalog)
    for rel in CODE["extra"]:
        publish_file(rel, out, CODE["name"], catalog)
    for d in derivations:
        publish_file(d["script"], out, "Derivation checks", catalog)
    for ex in examples:
        for f in ex["files"]:
            publish_file(f["path"], out, f"Example: {ex['title']}", catalog)
    files = sorted(catalog.values(), key=lambda f: (f["group"] != CODE["name"], f["group"], f["path"]))

    (out / "data" / "files.json").write_text(json.dumps(files, indent=1))
    (out / "data" / "equation-anchors.json").write_text(json.dumps(anchors, indent=1))
    (out / "data" / "derivation-checks.json").write_text(json.dumps(derivations, indent=1))
    (out / "data" / "examples.json").write_text(json.dumps(
        [{k: ex.get(k) for k in ("id", "title", "labels", "status", "files", "summary")}
         for ex in examples], indent=1))
    (out / "data" / "site.json").write_text(json.dumps({"repository": REPOSITORY, "revision": rev,
                                                         "code_label": CODE["label"]}))

    # Manuscript page.
    mathjax = ("<script>window.MathJax={tex:{macros:%s,tags:'none'},svg:{fontCache:'global'}};"
               "</script>\n<script defer src=\"static/vendor/tex-svg.js\"></script>"
               % json.dumps(meta["macros"]))
    body = MANUSCRIPT_BODY.format(
        repo=REPOSITORY, rev=rev, code_label=html.escape(CODE["label"]),
        legend=legend(anchors, derivations),
        reproduce_link='<a href="reproduce/index.html">Reproduce every figure</a>' if HAS_EXAMPLES else "",
        code_description=CODE["description"], rev_short=rev[:10], title=html.escape(meta["title"]),
        author=byline(meta), affiliations=affiliation_list(meta),
        body=(manuscript / "body.html").read_text().replace('src="fig/', 'src="manuscript/fig/'))
    typo = (meta.get("line_breaks") or {}).get("typography") or {}
    body_attrs = ""
    if typo:
        body_attrs = (f'style="--tex-textwidth:{typo["textwidth_pt"]}pt;--tex-size:{typo["font_size_pt"]}pt;'
                      f'--tex-baseline:{typo["baselineskip_pt"]}pt"')
    (out / "index.html").write_text(page(meta["title"], body, base=".", current="Manuscript",
                                         extra_head=mathjax, attrs=body_attrs,
                                         scripts='<script src="static/manuscript.js"></script>'))

    # Code viewer.
    viewer = """<div class="viewer">
<div class="viewer-head"><select id="picker" aria-label="Source file"></select>
<span id="path"></span><span id="count"></span><a id="github" target="_blank" rel="noopener">GitHub</a></div>
<div id="code" class="codebody"></div></div>"""
    (out / "code" / "viewer.html").write_text(page(
        "Source viewer", viewer, base="..", current="Code",
        attrs='class="viewer-page"',
        scripts='<script src="../static/vendor/highlight.min.js"></script>'
                '<script src="../static/viewer.js"></script>'))

    # Reproduction pages.
    rdir = out / "reproduce"
    rdir.mkdir()
    rows = []
    for ex in examples:
        shutil.copy2(ROOT / ex["dir"] / "README.md", rdir / f"{ex['id']}.md")
        labels = ", ".join(f'<a href="../index.html#{l}">{meta["labels"].get(l, l)}</a>'
                           for l in ex.get("labels", []))
        rows.append(f'<tr><td><a href="{ex["id"]}.html">{html.escape(ex["title"])}</a></td>'
                    f'<td>{labels}</td><td><span class="badge {ex["status"]}">{ex["status"]}</span></td>'
                    f'<td>{html.escape(ex.get("cost", ""))}</td></tr>')
        doc = f"""<div class="doc"><p><span id="status" class="badge"></span>
<a href="{REPOSITORY}/tree/{rev}/{ex['dir']}">{ex['dir']}/ on GitHub</a></p>
<div id="readme"></div>
<h2>Every file this example uses</h2>
<table><tbody id="files"></tbody></table></div>"""
        (rdir / f"{ex['id']}.html").write_text(page(
            ex["title"], doc, base="..", current="Reproduce", attrs=f'data-example="{ex["id"]}"',
            scripts='<script src="../static/vendor/marked.min.js"></script>'
                    '<script src="../static/vendor/highlight.min.js"></script>'
                    '<script src="../static/example.js"></script>'))
    index = f"""<div class="doc"><h1>Reproducing the manuscript</h1>
<p>{CONFIG["examples_intro"]}</p>
<p>{CONFIG["examples_setup_note"]}</p>
<table><thead><tr><th>Example</th><th>Manuscript items</th><th>Status</th><th>Cost</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>"""
    (rdir / "index.html").write_text(page("Reproduce", index, base="..", current="Reproduce"))
    setup_md = ROOT / CONFIG["examples_dir"] / "SETUP.md"
    if setup_md.exists():
        shutil.copy2(setup_md, rdir / "setup.md")
        (rdir / "setup.html").write_text(page(
            "Building the application",
            '<div class="doc"><div id="readme"></div></div>', base="..", current="Reproduce",
            scripts='<script src="../static/vendor/marked.min.js"></script>'
                    '<script src="../static/vendor/highlight.min.js"></script>'
                    '<script>fetch("setup.md").then(r=>r.text()).then(t=>{'
                    'document.getElementById("readme").innerHTML=marked.parse(t);'
                    'document.querySelectorAll("pre code").forEach(e=>hljs.highlightElement(e));});'
                    'if(new URLSearchParams(location.search).get("embed"))document.body.classList.add("embedded");</script>'))

    linked = sum(1 for a in anchors if a["implementations"])
    missing = sum(len(e["missing"]) for e in examples)
    checked = len({l for d in derivations for l in d["labels"]})
    print(f"site: {out} | {linked}/{len(anchors)} equations linked to code | "
          f"{checked} equations with derivation checks | "
          f"{len(examples)} examples | {len(files)} source files | {missing} missing example files")
    for e in examples:
        for m in e["missing"]:
            print(f"  missing in {e['id']}: {m}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
