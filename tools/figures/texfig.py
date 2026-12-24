#!/usr/bin/env python3
"""Matplotlib figures typeset by the paper's own LaTeX (PGF backend).

Every manuscript figure is drawn with matplotlib and exported to PGF, so its
text is set by the paper's TeX engine in the paper's fonts and sizes. A figure
is made at its final printed width (a fraction of the text width) and is never
scaled in the manuscript, so 9 pt in the figure is 9 pt on the page.

    import sys; from pathlib import Path
    ROOT = Path(__file__).resolve().parents[N]          # paper repository root
    sys.path.insert(0, str(ROOT / ".agent/shared/tools/figures"))
    import texfig
    texfig.setup()                                       # before pyplot is used
    fig, axes = texfig.figure(width=1.0, aspect=0.38, ncols=2)
    ...
    texfig.save(fig, ROOT / "figures/capillary-band")

save() writes <stem>.pgf for the manuscript and <stem>.pdf, compiled from the
same PGF with the same engine and preamble, for previews and the HTML site.
Include the figure with \\import{<dir>/}{<stem>.pgf} (packages pgf and import);
\\import also finds the PNG side files of rasterized artists.

Paper settings come from an optional figure-style.json in the repository root:
{"texsystem": "lualatex", "textwidth_pt": 469.755, "font_size_pt": 9,
 "preamble": ["\\\\usepackage{fontspec}", ...]}. Defaults suit an 11 pt article
with 1 in margins set in Latin Modern by LuaLaTeX.

Command line (from the paper root):
  texfig.py --check FILE.pdf ...   fail unless every font is a TeX font
  texfig.py --audit [main.tex]     list each figure the manuscript includes and
                                   whether it is a conforming PGF figure
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULTS = {
    "texsystem": "lualatex",
    "textwidth_pt": 469.755,      # 11 pt article, 1 in margins (6.5 in)
    "font_size_pt": 9.0,          # \footnotesize at 11 pt
    "preamble": [
        "\\usepackage{fontspec}",  # LuaLaTeX/XeLaTeX: Latin Modern, as the paper
        "\\usepackage{amsmath,amssymb,bm}",
    ],
}
# Fonts a TeX-typeset figure may contain (Latin Modern, Computer Modern, AMS).
TEX_FONT = re.compile(r"(LMRoman|LMSans|LMMono|LMMath|LatinModern|CMR|CMMI|CMSY|CMEX|CMBX|CMTI|CMSS|"
                      r"MSAM|MSBM|EUFM|EURM|RSFS|lmroman|lmsans|lmmono|latinmodern)", re.I)

_config: dict | None = None


def root() -> Path:
    return Path(os.environ.get("TEXFIG_ROOT", os.getcwd())).resolve()


def config() -> dict:
    """Paper settings: figure-style.json over DEFAULTS (searched upward from cwd)."""
    global _config
    if _config is None:
        cfg = dict(DEFAULTS)
        for d in [root(), *root().parents]:
            f = d / "figure-style.json"
            if f.is_file():
                cfg.update(json.loads(f.read_text()))
                break
            if (d / ".git").exists():
                break
        _config = cfg
    return _config


def setup(font_size: float | None = None, **rc) -> None:
    """Select the PGF backend and the paper's fonts; extra rcParams override.

    font_size (pt) replaces the paper's figure size for this figure, e.g. 8 for
    a small multi-panel figure; ticks and legends stay 1 pt smaller.
    Figure and axes backgrounds are transparent; pass e.g.
    **{"figure.facecolor": "white"} for an opaque figure.
    """
    import matplotlib
    matplotlib.use("pgf")
    cfg = config()
    size = float(font_size or cfg["font_size_pt"])
    matplotlib.rcParams.update({
        "pgf.texsystem": cfg["texsystem"],
        "pgf.rcfonts": False,             # text takes the document's fonts
        "pgf.preamble": "\n".join(cfg["preamble"]),
        "text.usetex": False,             # PGF passes text and $math$ to TeX itself
        "font.family": "serif",
        "font.size": size,
        "axes.labelsize": size,
        "axes.titlesize": size,
        "legend.fontsize": size - 1,
        "xtick.labelsize": size - 1,
        "ytick.labelsize": size - 1,
        "axes.linewidth": 0.6,
        "lines.linewidth": 1.0,
        "lines.markersize": 3.5,
        "xtick.major.width": 0.6,
        "ytick.major.width": 0.6,
        "figure.facecolor": "none",       # transparent: the page shows through
        "axes.facecolor": "none",
        "savefig.facecolor": "none",
        "savefig.edgecolor": "none",
        "legend.facecolor": "white",      # legends stay opaque over data
        "savefig.dpi": 300,               # only rasterized artists use it
        "savefig.bbox": "standard",       # never "tight": it changes the width
        "figure.constrained_layout.use": True,
    })
    matplotlib.rcParams.update(rc)


def size(width: float = 1.0, aspect: float = 0.62) -> tuple[float, float]:
    """(w, h) in inches for a figure `width` text widths wide, h = aspect * w."""
    w = config()["textwidth_pt"] * width / 72.27
    return w, w * aspect


def figure(width: float = 1.0, aspect: float = 0.62, **subplots):
    """plt.subplots at the printed size: width in text widths, aspect = h / w."""
    import matplotlib.pyplot as plt
    return plt.subplots(figsize=size(width, aspect), **subplots)


def save(fig, stem, close: bool = True) -> tuple[Path, Path]:
    """Write <stem>.pgf and <stem>.pdf (same TeX typesetting); return both paths."""
    import matplotlib
    import matplotlib.pyplot as plt
    if matplotlib.get_backend().lower() != "pgf":
        raise RuntimeError("call texfig.setup() before creating figures")
    stem = Path(stem)
    stem = stem.with_suffix("") if stem.suffix in (".pgf", ".pdf", ".png") else stem
    stem.parent.mkdir(parents=True, exist_ok=True)
    pgf, pdf = stem.with_name(stem.name + ".pgf"), stem.with_name(stem.name + ".pdf")
    fig.savefig(pgf)
    _self_contained(pgf)
    # The PDF records which PGF it was typeset from, so staleness does not depend on
    # file times (a fresh clone gives every file the same, arbitrary order).
    fig.savefig(pdf, metadata={"Subject": STAMP + _digest(pgf)})
    if close:
        plt.close(fig)
    return pgf, pdf


MARKER = "%% Made by texfig.save (research-agent-workflows tools/figures/texfig.py)\n"
STAMP = "texfig-pgf-sha256:"


def _digest(pgf: Path) -> str:
    return hashlib.sha256(pgf.read_bytes()).hexdigest()


def _self_contained(pgf: Path) -> None:
    """Let the .pgf compile in any preamble that loads pgf: define \\mathdefault.

    Matplotlib writes tick labels as $\\mathdefault{...}$ and expects the
    document to define the macro; \\providecommand keeps a paper's own definition.
    """
    text = pgf.read_text()
    line = "\\providecommand{\\mathdefault}[1]{#1}%\n"
    if line in text and MARKER in text:
        return
    lines = [l for l in text.splitlines(keepends=True) if l not in (line, MARKER)]
    first = next(i for i, l in enumerate(lines) if not l.startswith("%"))
    pgf.write_text("".join(lines[:first]) + MARKER + line + "".join(lines[first:]))


def opaque(pgf_text: str) -> bool:
    """True when the figure paints a background: its first path after the bounding box is filled."""
    for m in re.finditer(r"\\pgfusepath\{([^}]*)\}", pgf_text):
        if "bounding box" in m.group(1):
            continue
        return "fill" in m.group(1)
    return False


def pdf_stamp(pdf: Path) -> str | None:
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    m = re.search(r"^Subject:\s*" + re.escape(STAMP) + r"([0-9a-f]{64})", out, re.M)
    return m.group(1) if m else None


def tracked(path: Path) -> bool:
    try:
        code = subprocess.run(["git", "ls-files", "--error-unmatch", str(path)], cwd=path.parent,
                              capture_output=True).returncode
        return code != 1   # 1: inside a repository but not tracked; 128: no repository
    except FileNotFoundError:
        return True


def fonts(pdf: Path) -> list[str]:
    out = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True, check=True).stdout
    return [line.split()[0].split("+")[-1] for line in out.splitlines()[2:] if line.strip()]


def check(pdf: Path) -> list[str]:
    """Fonts in `pdf` that are not TeX fonts (empty when the figure conforms)."""
    return [f for f in fonts(pdf) if not TEX_FONT.search(f)]


def _strip_comments(tex: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", tex)


def _site() -> dict:
    """The companion site's settings (site/site.json), when the paper has one."""
    f = root() / "site" / "site.json"
    return json.loads(f.read_text()) if f.is_file() else {}


def _expand_inputs(tex: str, macros: dict) -> str:
    """The paper's \\input wrappers (site.json input_macros) as \\input{path from the root}."""
    import posixpath
    for name, prefix in macros.items():
        tex = re.sub(r"\\" + re.escape(name) + r"\{([^}#]+)\}",
                     lambda m, p=prefix: "\\input{" + posixpath.normpath(posixpath.join(p, m.group(1))) + "}",
                     tex)
    return tex


def audit(main: Path) -> int:
    """Report every graphic the manuscript includes; nonzero if any does not conform.

    With a site/site.json, paths resolve from the repository root and its input_macros
    are followed, exactly as the preprint renderer reads the manuscript."""
    seen, bad = set(), 0
    site = _site()
    base = root() if site else main.parent
    macros = site.get("input_macros", {})

    def walk(path: Path):
        nonlocal bad
        if path in seen or not path.is_file():
            return
        seen.add(path)
        tex = _expand_inputs(_strip_comments(path.read_text(errors="replace")), macros)
        for m in re.finditer(r"\\(?:input|include)\{([^}]+)\}", tex):
            name = m.group(1)
            if "#" in name:
                continue
            if name.endswith(".pgf"):
                bad += report(base / name)
                continue
            walk(base / (name if name.endswith(".tex") else name + ".tex"))
        for m in re.finditer(r"\\(?:sub)?import\{([^}]*)\}\{([^}]+)\}", tex):
            if m.group(2).endswith(".pgf"):
                before = tex[max(0, m.start() - 80):m.start()]
                if re.search(r"\\(?:resizebox|scalebox|adjustbox)\b[^\n]*\Z", before):
                    print(f"SCALED   {m.group(1)}{m.group(2)}  ({path.relative_to(base)}): make it at its "
                          "printed width with texfig.figure(width=...) and \\import it unscaled")
                    bad += 1
                    continue
                bad += report(base / m.group(1) / m.group(2))
        for m in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", tex):
            print(f"NOT PGF  {m.group(1)}  ({path.relative_to(base)}): "
                  "draw it with matplotlib and texfig.save(), then \\import the .pgf")
            bad += 1

    def report(pgf: Path) -> int:
        pdf = pgf.with_suffix(".pdf")
        rel = pgf.relative_to(base) if pgf.is_relative_to(base) else pgf
        if not pgf.is_file():
            print(f"MISSING  {rel}")
            return 1
        text = pgf.read_text(errors="replace")
        if opaque(text):
            print(f"OPAQUE   {rel}: figure background is painted; keep texfig.setup() transparency")
            return 1
        stamp = pdf_stamp(pdf) if pdf.is_file() else None
        if not pdf.is_file() or (stamp and stamp != _digest(pgf)) or \
                (not stamp and pdf.stat().st_mtime < pgf.stat().st_mtime - 1):
            print(f"STALE    {rel}: {pdf.name} missing or not typeset from this PGF; re-run its generator (texfig.save)")
            return 1
        if not tracked(pgf):
            print(f"UNTRACKED {rel}: commit the figure (keep it out of build/ and other ignored paths)")
            return 1
        foreign = check(pdf)
        if foreign:
            print(f"FONTS    {rel}: non-TeX fonts {', '.join(foreign)}")
            return 1
        print(f"ok       {rel}")
        return 0

    walk(main)
    return bad


def main(argv: list[str]) -> int:
    if argv[:1] == ["--check"]:
        failed = 0
        for f in argv[1:]:
            foreign = check(Path(f))
            print(f"{'FONTS' if foreign else 'ok'}  {f}" + (f": {', '.join(foreign)}" if foreign else ""))
            failed += bool(foreign)
        return 1 if failed else 0
    if argv[:1] == ["--audit"]:
        main_tex = Path(argv[1]) if len(argv) > 1 else root() / _site().get("main_tex", "main.tex")
        bad = audit(main_tex.resolve())
        print(f"{bad} nonconforming figure(s)")
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
