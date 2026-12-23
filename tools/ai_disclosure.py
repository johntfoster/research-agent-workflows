#!/usr/bin/env python3
"""Generate a manuscript AI-use disclosure from Git history and a registry.

Shared core tool. The project keeps its paths and wording in
provenance/ai-use.yml (JSON, a strict YAML subset). The tool/model list is
derived from the `AI model(s):` lines of manuscript-affecting commits and
merged with the registry's historical entries; models seen in history but
absent from the registry are added to it (names from tools/ai_models.json).

Modes: default (write); --check (CI: fail if the registry or the statement
lags the history); --hook (pre-commit: include the pending message, stage).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


REGISTRY = Path("provenance/ai-use.yml")
DEFAULT_OUTPUTS = {"markdown": "provenance/AI_USE.md", "latex": "provenance/ai_use_statement.tex"}
MODEL_TABLE = Path(__file__).resolve().parent / "ai_models.json"
DEFAULT_LABORATORY = (
    "serves as a reproducible computational laboratory, providing the pinned "
    "software environment and scripts needed to rerun the calculations and "
    "regenerate the figures and manuscript."
)


def git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=root, check=False, text=True, capture_output=True
    )
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout.strip()


def repository_root() -> Path:
    return Path(git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()


def load_registry(root: Path) -> dict[str, Any]:
    # JSON is a strict, dependency-free subset of YAML. The .yml file therefore
    # remains usable by YAML tooling while fresh clones need only Python.
    data = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("unsupported provenance schema_version")
    status = data.get("disclosure", {}).get("status")
    if status not in {"active", "submission-frozen"}:
        raise ValueError("disclosure.status must be active or submission-frozen")
    paths = data.get("manuscript_paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise ValueError("manuscript_paths must be a nonempty list of paths")
    for path in paths:
        candidate = Path(path)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError(f"manuscript path must be repository-relative: {path}")
    return data


def commit_record(root: Path, revision: str, paths: list[str] | None = None) -> dict[str, str]:
    args = ["log", "-1", "--format=%H%x09%aI", revision]
    if paths:
        args.extend(["--", *paths])
    line = git(root, *args)
    if not line:
        raise RuntimeError(f"no Git commit found for {revision}")
    commit_hash, timestamp = line.split("\t", 1)
    return {"commit": commit_hash, "date": timestamp[:10]}


def first_manuscript_commit(root: Path, paths: list[str]) -> dict[str, str]:
    output = git(root, "log", "--reverse", "--format=%H%x09%aI", "--", *paths)
    if not output:
        raise RuntimeError("no manuscript-touching commit found")
    commit_hash, timestamp = output.splitlines()[0].split("\t", 1)
    return {"commit": commit_hash, "date": timestamp[:10]}


def human_date(value: str) -> str:
    parsed = dt.date.fromisoformat(value)
    return f"{parsed.day} {parsed.strftime('%B %Y')}"


def latex_escape(value: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(character, character) for character in value)


def tool_phrase(tools: list[dict[str, Any]], latex: bool = False) -> str:
    entries = []
    for item in tools:
        name = item["name"]
        versions = item.get("model_versions")
        if versions:
            name += f" ({', '.join(versions)})"
        else:
            name += " (model versions were not consistently recorded)"
        entries.append(latex_escape(name) if latex else name)
    if len(entries) == 1:
        return entries[0]
    if len(entries) == 2:
        return f"{entries[0]} and {entries[1]}"
    return ", ".join(entries[:-1]) + f", and {entries[-1]}"


def coverage(root: Path, registry: dict[str, Any], pending_date: str | None) -> dict[str, str]:
    status = registry["disclosure"]["status"]
    if status == "submission-frozen":
        tag = registry["disclosure"].get("submission_tag")
        if not tag:
            raise ValueError("submission-frozen disclosure requires submission_tag")
        # The tag, rather than a hash embedded in the commit itself, identifies
        # the immutable submission snapshot without a self-reference problem.
        git(root, "rev-parse", "--verify", f"refs/tags/{tag}")
        record = commit_record(root, tag)
        return {"kind": "final", "date": record["date"], "tag": tag}
    if pending_date:
        dt.date.fromisoformat(pending_date)
        return {"kind": "pending", "date": pending_date}
    record = commit_record(root, "HEAD")
    return {"kind": "latest", "date": record["date"], "commit": record["commit"]}


def generator(registry: dict[str, Any]) -> str:
    return registry.get("generator", ".agent/shared/tools/ai_disclosure.py")


def laboratory_text(registry: dict[str, Any], codespace_url: str | None, latex: bool) -> str:
    if not codespace_url:
        return ""
    wording = (registry.get("wording") or {}).get("laboratory", DEFAULT_LABORATORY)
    if latex:
        return "The configured \\href{" + codespace_url + "}{GitHub Codespace} " + latex_escape(wording)
    return f"The configured [GitHub Codespace]({codespace_url}) {wording}"


def statement_parts(registry: dict[str, Any], latex: bool) -> tuple[str, str, str]:
    """Return (subject, responsibility text, retain line) for the journal statement.

    ai-use.yml may set ``wording.authors: "plural"`` (co-authored papers: "the
    authors") and ``wording.responsibility`` (replaces the default sentences that
    follow the list of uses, e.g. a paper's own approval sentence).
    """
    wording = registry.get("wording") or {}
    plural = str(wording.get("authors", "single")).lower() in {"plural", "multiple", "many"}
    subject = "the authors" if plural else "the author"
    cap = subject[0].upper() + subject[1:]
    custom = wording.get("responsibility")
    if custom:
        text = latex_escape(custom) if latex else custom
    else:
        verb_take = "take" if plural else "takes"
        text = (f"{cap} determined the scientific questions, theoretical structure, assumptions, "
                "mathematical arguments, physical interpretations, and final wording. Every accepted "
                f"change was reviewed by {subject}; equations and citations were checked against "
                "manuscript source and primary literature as applicable, and computational changes "
                "were subjected to the repository's applicable validation procedures. AI output was "
                "not treated as a scholarly source or credited with authorship. "
                f"{cap} {verb_take} full responsibility for the accuracy, originality, and integrity of the work.")
    retain = f"{cap} {'retain' if plural else 'retains'} responsibility for the work."
    return subject, text, retain


def render_markdown(registry: dict[str, Any], first: dict[str, str], end: dict[str, str]) -> str:
    start = human_date(first["date"])
    finish = human_date(end["date"])
    tools = tool_phrase(registry["tools"])
    model_record = registry["disclosure"].get("model_record", "Model versions remain unknown where request metadata is unavailable.")
    session_record = registry["disclosure"].get("session_coverage_record")
    session_link = f"[Session coverage and model evidence]({Path(session_record).name})" if session_record else "No supplemental session inventory is registered."
    if end["kind"] == "final":
        end_description = f"the final manuscript commit on {finish}, identified by tag `{end['tag']}`"
        state = "Submission-frozen"
    else:
        # Active output deliberately uses a date-only endpoint. A pre-commit
        # hook cannot know its containing commit hash, and embedding different
        # pending/latest wording would make the committed file instantly stale.
        end_description = f"the latest covered commit on {finish}"
        state = "Active"
    uses = "; ".join(registry["uses"])
    checks = "\n".join(f"- {item}" for item in registry["verification"])
    public_url = registry["project"].get("public_repository_url")
    public_record = public_url or "Unknown: a public repository URL has not yet been assigned."
    development_record = registry["disclosure"].get("development_record", "")
    codespace_url = registry["project"].get("codespace_url")
    laboratory = laboratory_text(registry, codespace_url, latex=False)
    subject, responsibility, retain = statement_parts(registry, latex=False)
    return f"""<!-- Generated by {generator(registry)}; edit provenance/ai-use.yml instead. -->
# AI-use provenance

Status: **{state}**

## Journal-facing statement

From {start} through {end_description}, {subject} used {tools} within an author-directed, version-controlled manuscript-development workflow. {model_record} AI assistance was used for {uses}. {responsibility}

{laboratory}

## Record boundaries

- First manuscript-touching commit: `{first['commit']}` ({start}).
- Coverage endpoint: {end_description}.
- Public record: {public_record}
- Model versions: {model_record}
- Supplemental development record: {session_link}
- Git records accepted changes. It is not a complete transcript of prompts, rejected suggestions, transient output, or undocumented historical sessions.

{development_record}

## Recorded uses

""" + "\n".join(f"- {item[0].upper() + item[1:]}." for item in registry["uses"]) + f"""

## Human verification and responsibility

{checks}
- AI output was not treated as a scholarly source.
- {retain}
"""


def render_latex(registry: dict[str, Any], first: dict[str, str], end: dict[str, str]) -> str:
    start = human_date(first["date"])
    finish = human_date(end["date"])
    tools = tool_phrase(registry["tools"], latex=True)
    model_record = latex_escape(registry["disclosure"].get("model_record", ""))
    if end["kind"] == "final":
        endpoint = f"the final manuscript commit on {finish}, identified by tag {latex_escape(end['tag'])}"
    else:
        endpoint = f"the latest covered commit on {finish}"
    uses = latex_escape("; ".join(registry["uses"])).replace("LaTeX", r"\LaTeX{}")
    development_record = latex_escape(registry["disclosure"].get("development_record", ""))
    public_url = registry["project"].get("public_repository_url")
    codespace_url = registry["project"].get("codespace_url")
    laboratory = laboratory_text(registry, codespace_url, latex=True)
    subject, responsibility, retain = statement_parts(registry, latex=True)
    public_record = (
        "The repository at \\url{" + public_url + "} is available for inspection "
        "of the manuscript's changes and development history."
        if public_url else ""
    )
    return f"""% Generated by {generator(registry)}; edit provenance/ai-use.yml instead.
\\section*{{Declaration of generative AI and AI-assisted technologies}}

From {start} through {endpoint}, {subject} used {tools} within an author-directed, version-controlled manuscript-development workflow. {model_record} AI assistance was used for {uses}. {responsibility}

{public_record}
{laboratory}

{development_record}
"""


def update(path: Path, content: str, check: bool) -> bool:
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return True
    if check:
        print(f"stale generated file: {path}", file=sys.stderr)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"updated {path}")
    return True


# ---------------------------------------------------------------------------
# History-derived tool and model list
# ---------------------------------------------------------------------------

MODEL_LINE = re.compile(r"^\s*(?:[-*]\s*)?AI model\(s\):\s*(.*)$", re.IGNORECASE)
ID_TOKEN = re.compile(r"(?<![\w./:-])([a-z][a-z0-9-]*/)?([a-z][a-z0-9]*(?:[-.:][a-z0-9_]+)+)(?![\w/])", re.IGNORECASE)


def load_table(path: Path = MODEL_TABLE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical(identifier: str) -> str:
    """Model id without provider prefix, lower case (e.g. claude-opus-5-5)."""
    return identifier.strip().lower().rsplit("/", 1)[-1]


def harness_of(text: str, table: dict[str, Any]) -> str | None:
    lowered = text.lower()
    for keyword, name in table["harnesses"].items():
        if re.search(r"(?<![\w/-])" + re.escape(keyword) + r"(?![\w-])", lowered):
            return name
    return None


def models_in_line(line: str, table: dict[str, Any]) -> list[tuple[str, str | None]]:
    """(model id as written, harness or None) pairs recognized on one line.

    Recognizes ids in the mapping table (with or without a provider prefix),
    display names from the table (e.g. "Claude Opus 5.5"), and other
    id-shaped tokens of a known provider prefix. Each comma/semicolon
    clause is attributed to the harness named in it, else the line's.
    """
    models = table["models"]
    names = {entry["name"].lower(): key for key, entry in models.items()}
    found: list[tuple[str, str | None]] = []
    line_harness = harness_of(ID_TOKEN.sub(" ", line), table)
    for clause in re.split(r"[;,]|\band\b", line):
        harness = harness_of(ID_TOKEN.sub(" ", clause), table) or line_harness
        seen: set[str] = set()
        for match in ID_TOKEN.finditer(clause):
            token = match.group(0)
            key = canonical(token)
            prefix = (match.group(1) or "").rstrip("/").lower()
            if key in table.get("ignore", []):
                continue
            if key in models or prefix in table["providers"]:
                if key not in seen:
                    seen.add(key)
                    found.append((token, harness))
        lowered = clause.lower()
        for name, key in names.items():
            if key not in seen and re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", lowered):
                seen.add(key)
                found.append((key, harness))
    return found


def history_models(root: Path, paths: list[str], since: str | None,
                   pending_message: str | None, table: dict[str, Any]) -> list[tuple[str, str | None]]:
    revision = ["HEAD"]
    if since:
        try:
            git(root, "rev-parse", "--verify", "--quiet", f"{since}^")
            revision = [f"{since}^..HEAD"]
        except RuntimeError:
            revision = ["HEAD"]  # since is a root commit: whole history
    try:
        log = git(root, "log", "--format=%B%x1e", *revision, "--", *paths)
    except RuntimeError:
        log = ""  # unborn branch or missing boundary commit
    messages = [m for m in log.split("\x1e") if m.strip()]
    if pending_message:
        messages.append(pending_message)
    found: list[tuple[str, str | None]] = []
    for message in messages:
        for line in message.splitlines():
            match = MODEL_LINE.match(line)
            if match:
                found.extend(models_in_line(match.group(1), table))
    return found


def merge_history(registry: dict[str, Any], observed: list[tuple[str, str | None]],
                  table: dict[str, Any]) -> list[str]:
    """Add models seen in history but absent from the registry. Returns notes."""
    notes: list[str] = []
    tools = registry.setdefault("tools", [])
    for token, harness in observed:
        key = canonical(token)
        entry = table["models"].get(key)
        prefix = token.lower().rsplit("/", 1)[0] if "/" in token else None
        provider = entry["provider"] if entry else table["providers"].get(prefix or "", prefix or "Unknown")
        tool_name = harness or (entry or {}).get("tool") or table["default_tool"].get(provider, provider)
        # Already recorded under any tool?  The registry's attribution is
        # authoritative (a commit line can name a second harness, e.g. "model X;
        # Codex worker for Y"), so history only adds models that are missing.
        if any(key in {canonical(i) for i in t.get("model_identifiers", [])} for t in tools):
            continue
        tool = next((t for t in tools if t["name"] == tool_name), None)
        display = entry["name"] if entry else key
        if tool is None:
            tool = {"name": tool_name, "provider": table["harness_providers"].get(tool_name, provider),
                    "model_versions": [], "model_versions_status": "derived_from_commit_history",
                    "model_identifiers": []}
            tools.append(tool)
        tool.setdefault("model_versions", []).append(display)
        tool.setdefault("model_identifiers", []).append(token if "/" in token else key)
        notes.append(f"added {display} ({key}) to {tool_name}" + ("" if entry else " [unmapped id: add it to ai_models.json]"))
    return notes


def outputs(registry: dict[str, Any]) -> dict[str, Path]:
    configured = {**DEFAULT_OUTPUTS, **(registry.get("outputs") or {})}
    return {kind: Path(value) for kind, value in configured.items()}


def freeze_active(root: Path) -> bool:
    try:
        value = git(root, "config", "--bool", "--get", "research.manuscriptFreeze")
    except RuntimeError:
        value = ""
    return (value or "true") == "true"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if the registry or generated files lag the history")
    parser.add_argument("--hook", action="store_true",
                        help="pre-commit mode: include $AI_DISCLOSURE_MESSAGE_FILE, use today's date, stage outputs")
    parser.add_argument("--pending-date", metavar="YYYY-MM-DD",
                        help="describe the pending commit using this date")
    parser.add_argument("--pending-message", type=Path, metavar="FILE",
                        help="also read AI model(s) lines from this not-yet-committed message")
    parser.add_argument("--no-history", action="store_true", help="registry only (legacy behaviour)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = repository_root()
    if args.hook:
        if freeze_active(root):
            return 0  # manuscript freeze: the freeze hook owns this commit
        args.pending_date = args.pending_date or dt.date.today().isoformat()
        env_message = os.environ.get("AI_DISCLOSURE_MESSAGE_FILE")
        if env_message and not args.pending_message:
            args.pending_message = Path(env_message)
    registry_path = root / REGISTRY
    original = registry_path.read_text(encoding="utf-8")
    registry = load_registry(root)
    local = registry.get("local_generator")
    if local:
        # The paper renders its own wording with a local generator; the shared
        # renderer would replace that wording, so delegate the check or update.
        script = (root / local).resolve()
        if root.resolve() not in script.parents or not script.is_file():
            print(f"ai-disclosure: local_generator not found in repository: {local}", file=sys.stderr)
            return 1
        cmd = [sys.executable, str(script)]
        if args.check:
            cmd.append("--check")
        if args.pending_date:
            cmd += ["--pending-date", args.pending_date]
        return subprocess.run(cmd, cwd=root).returncode
    first = first_manuscript_commit(root, registry["manuscript_paths"])
    ok = True
    if not args.no_history and (registry.get("history") or {}).get("derive_tools", True):
        table = load_table()
        since = (registry.get("history") or {}).get("since_commit") or first["commit"]
        pending = args.pending_message.read_text(encoding="utf-8") if args.pending_message else None
        observed = history_models(root, registry["manuscript_paths"], since, pending, table)
        for note in merge_history(registry, observed, table):
            print(f"ai-disclosure: {note}", file=sys.stderr)
        merged = json.dumps(registry, indent=2, ensure_ascii=False) + "\n"
        if merged != original:
            if args.check:
                print(f"stale registry: {REGISTRY} lacks models recorded in history", file=sys.stderr)
                ok = False
            else:
                registry_path.write_text(merged, encoding="utf-8")
                print(f"updated {registry_path}")
    end = coverage(root, registry, args.pending_date)
    targets = outputs(registry)
    results = [
        update(root / targets["markdown"], render_markdown(registry, first, end), args.check),
        update(root / targets["latex"], render_latex(registry, first, end), args.check),
    ]
    if args.hook:
        git(root, "add", "--", str(REGISTRY), str(targets["markdown"]), str(targets["latex"]))
    return 0 if ok and all(results) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2)
