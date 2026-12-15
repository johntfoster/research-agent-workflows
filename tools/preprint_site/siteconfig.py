"""Paper-repository settings for the preprint-site tools.

The tools live in the shared workflow core; everything specific to one paper
lives in that paper's repository:

  site/site.json                     settings (this module's DEFAULTS, overridden)
  site/data/equation-anchors.json    equation label -> implementing source lines
  site/data/derivation-checks.json   equation label -> symbolic derivation checks
  site/manuscript/                   rendered manuscript (render_manuscript.py)
  site/static/                       optional overlay over the shared static assets
  <examples_dir>/<id>/example.json   reproduction recipes

Run the tools from the paper repository root, or set PREPRINT_SITE_ROOT.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
STATIC = TOOLS / "static"
ROOT = Path(os.environ.get("PREPRINT_SITE_ROOT") or Path.cwd()).resolve()
SITE = ROOT / "site"

DEFAULTS = {
    "repository": "",
    "brand": "Companion site",
    "main_tex": "main.tex",
    "macros_tex": "defs.tex",
    "bib": "all.bib",
    "build_dir": "build",
    "html_drop_preamble_lines": [],
    "equation_label_prefix": "eq:",
    "exact_line_breaks": False,
    "pdf_engine": "lualatex",
    "anchor_label_prefixes": ["sec:", "fig:", "tab:", "app:"],
    "code": {"name": "Implementation", "label": "CODE",
             "description": "the implementing source at the line that evaluates the equation",
             "dirs": [], "suffixes": [], "exclude": ["/build/"], "extra": []},
    "examples_dir": "examples",
    "examples_intro": "Each example below has a page with the complete recipe and every file it uses.",
    "examples_setup_note": "",
    "output": ".agent-runtime/site",
    # A paper's own \\input wrappers, macro name -> directory its argument is relative to,
    # e.g. {"paperinput": "paper/", "figureinput": "figures/"}; read as plain \\input.
    "input_macros": {},
    # A matplotlib PGF figure with no PDF beside it: "stop" the render, or "typeset"
    # it alone (with pgf_preamble) into .agent-runtime/pgf-figures/.
    "pgf_without_pdf": "stop",
    "pgf_preamble": ["\\usepackage{lmodern}"],
}


def load() -> dict:
    path = SITE / "site.json"
    if not path.is_file():
        sys.exit(f"preprint-site: {path} not found; run from the paper repository root "
                 "or set PREPRINT_SITE_ROOT")
    cfg = json.loads(json.dumps(DEFAULTS))
    user = json.loads(path.read_text())
    code = {**cfg["code"], **user.pop("code", {})}
    cfg.update(user)
    cfg["code"] = code
    return cfg


CONFIG = load()


def expand_input_macros(text: str) -> str:
    """Rewrite the paper's input wrappers (site.json input_macros) as \\input{path from the root}."""
    import posixpath
    import re
    for name, prefix in CONFIG.get("input_macros", {}).items():
        def plain(m: "re.Match", prefix: str = prefix) -> str:
            path = posixpath.normpath(posixpath.join(prefix, m.group(1)))
            if not posixpath.splitext(path)[1] and (ROOT / f"{path}.pgf").is_file() \
                    and not (ROOT / f"{path}.tex").is_file():
                return "\\input{" + path + ".pgf}"   # a PGF figure wrapper such as \figureimport{x}
            return "\\input{" + (path[:-4] if path.endswith(".tex") else path) + "}"
        text = re.sub(r"\\" + re.escape(name) + r"\{([^}#]+)\}", plain, text)
    return text
