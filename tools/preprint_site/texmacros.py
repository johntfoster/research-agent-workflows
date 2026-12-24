"""Paper macros for MathJax: read from the macros file and the main file's preamble."""
from __future__ import annotations

import re

from siteconfig import CONFIG, ROOT


def braced(text: str, start: int) -> tuple[str, int]:
    """Return the contents of the brace group opening at text[start]."""
    assert text[start] == "{"
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1 : i], i + 1
    raise ValueError("unbalanced braces")


def mathjax_macros(defs: str) -> dict[str, object]:
    macros: dict[str, object] = {"bm": ["\\boldsymbol{#1}", 1]}
    for m in re.finditer(r"\\DeclareMathOperator\{\\(\w+)\}\{(\w+)\}", defs):
        macros[m.group(1)] = f"\\operatorname{{{m.group(2)}}}"
    for m in re.finditer(r"\\(?:re|provide)?newcommand\*?\{?\\(\w+)\}?(?:\[(\d)\])?(?=\s*\{)", defs):
        name = m.group(1)
        if name in {"boldsymbol", "mathdefault"}:   # font-setup redefinitions MathJax already handles
            continue
        start = m.end() + len(defs[m.end():]) - len(defs[m.end():].lstrip())
        try:
            body, _ = braced(defs, start)
        except ValueError:
            continue
        if re.search(r"@|\\csname|\\(?:input|include|import|IfFileExists|href|url)\b", body):
            continue   # file wrappers and internal plumbing, not math notation
        if m.group(0).startswith("\\provide") and name in macros:
            continue
        macros[name] = [body, int(m.group(2))] if m.group(2) else body
    return macros


def manuscript_defs() -> str:
    """Macro definitions MathJax needs: the macros file, then the main file's preamble.

    Papers keep notation in `macros_tex` (the bootstrapped layout) or directly in
    the preamble of `main_tex`; both are read, so neither layout loses macros.
    """
    parts = []
    mfile = ROOT / CONFIG["macros_tex"]
    if mfile.is_file():
        parts.append(mfile.read_text())
    main = ROOT / CONFIG["main_tex"]
    if main.is_file():
        parts.append(main.read_text().split("\\begin{document}", 1)[0])
    text = "\n".join(parts)
    return "\n".join(re.split(r"(?<!\\)%", line, 1)[0] for line in text.splitlines())
