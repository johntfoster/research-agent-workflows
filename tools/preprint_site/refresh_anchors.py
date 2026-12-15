#!/usr/bin/env python3
"""Keep equation -> source-line anchors attached to the code as it changes.

Each implementation anchor in site/data/equation-anchors.json stores
`anchor_text`, the stripped text of its principal line. This script:

  * records anchor_text for anchors that lack it (first run, or new anchors);
  * when the stored line no longer holds anchor_text, finds the occurrence of
    anchor_text nearest the old line and shifts line/line_end by the offset;
  * reports anchors whose file is gone or whose text cannot be found, and
    equation labels that no longer exist in the active manuscript.

    python3 .agent/shared/tools/preprint_site/refresh_anchors.py          # update in place and report
    python3 .agent/shared/tools/preprint_site/refresh_anchors.py --check  # report only; exit 1 on drift
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from siteconfig import CONFIG, ROOT, expand_input_macros  # noqa: E402

DATA = ROOT / "site" / "data" / "equation-anchors.json"
PREFIX = CONFIG["equation_label_prefix"]
MACROS = Path(CONFIG["macros_tex"]).with_suffix("").as_posix()


def active_labels() -> set[str]:
    labels: set[str] = set()

    def walk(text: str) -> None:
        text = expand_input_macros(text)
        labels.update(re.findall(r"\\label\{(" + re.escape(PREFIX) + r"[^}]+)\}", text))
        for name in re.findall(r"\\(?:input|include)\{([^}]+)\}", text):
            name = name[:-4] if name.endswith(".tex") else name
            if name != MACROS and not name.endswith(".pgf") and "#" not in name \
                    and (ROOT / f"{name}.tex").is_file():   # skip an \IfFileExists fallback branch
                walk((ROOT / f"{name}.tex").read_text())

    walk((ROOT / CONFIG["main_tex"]).read_text())
    return labels


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    raw = json.loads(DATA.read_text())
    equations = raw["equations"] if isinstance(raw, dict) else raw
    labels = active_labels()
    moved, recorded, broken, stale_labels = [], 0, [], []

    for eq in equations:
        if eq["label"] not in labels:
            stale_labels.append(eq["label"])
        for impl in eq.get("implementations", []):
            if not impl.get("line"):
                continue
            path = ROOT / impl["file"]
            if not path.exists():
                broken.append(f"{eq['label']}: {impl['file']} no longer exists")
                continue
            lines = [l.strip() for l in path.read_text(errors="replace").splitlines()]
            line = impl["line"]
            text = impl.get("anchor_text")
            if not text:
                if line <= len(lines):
                    impl["anchor_text"] = lines[line - 1]
                    recorded += 1
                continue
            if line <= len(lines) and lines[line - 1] == text:
                continue
            hits = [i + 1 for i, l in enumerate(lines) if l == text]
            if not hits:
                broken.append(f"{eq['label']}: '{text[:60]}' not found in {impl['file']}")
                continue
            new = min(hits, key=lambda n: abs(n - line))
            shift = new - line
            impl["line"] = new
            if impl.get("line_end"):
                impl["line_end"] += shift
            moved.append(f"{eq['label']}: {impl['file']} {line} -> {new}")

    covered = {eq["label"] for eq in equations}
    unmapped = sorted(labels - covered)
    for title, items in (("moved", moved), ("broken", broken),
                         ("labels no longer in the manuscript", stale_labels),
                         ("manuscript labels without an entry", unmapped)):
        if items:
            print(f"{title} ({len(items)}):")
            for item in items:
                print(f"  {item}")
    print(f"anchors: {recorded} recorded, {len(moved)} moved, {len(broken)} broken; "
          f"{len(stale_labels)} stale labels, {len(unmapped)} unmapped labels")

    if args.check:
        return 1 if (moved or broken or stale_labels or unmapped or recorded) else 0
    DATA.write_text(json.dumps(raw, indent=1) + "\n")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
