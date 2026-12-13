# v0.7.0 — live preview with Ask; lists, abstract, captions and broken formulas line for line

- Add `tools/preprint_site/watch.py`: a local live preview of the HTML preprint
  for writing and review. It re-renders from the PDF build (aux, bbl, line
  capture checked against the PDF), so the reviewed page follows the submitted
  PDF; it writes only under `.agent-runtime/preview/` and never touches the
  published `site/manuscript/`. Pages reload after each rebuild and keep their
  scroll position; a badge shows the build state or error, and the last good
  preview stays up when a build fails. Stdlib only; falls back to the next free
  port and records the address in `.agent-runtime/preview/url`.
- Rebuild per unit of work, not per save: a finished PDF build, an explicit
  `watch.py --request`, or site-data changes trigger it; source saves only with
  `--build-pdf`. `--hold`/`--release` pause and resume (holds expire after
  10 min); bursts are settled (`--settle`) and capped (`--max-wait`); builds are
  spaced by a cooldown of at least twice the last build; with no preview page
  open the preview is only marked out of date; an unchanged render input skips
  the render; builds run under `nice`. `AGENTS.shared.md` and
  `latex-workshop-recompile` now ask agents to build once per unit of work.
- Ask: select text in the preview, type a question, and it is queued in
  `.agent-runtime/preview/questions.jsonl` with the passage (formulas as TeX,
  line-break hyphens removed), its TeX source lines, section and preceding
  equation; a ready prompt is copied to the clipboard. `ask_inbox.py` hands
  questions to any agent; `--hook` delivers them through a Claude Code
  `UserPromptSubmit` hook.
- `render_manuscript.py`: `--output`, `--stage` (kept tex4ht working
  directory), `--passes` (one pass reuses the stage's cross-references; about
  15 s instead of 45 s here) and `--timings`; the line capture now runs
  alongside tex4ht. Three passes stay the default and reproduce the previous
  output byte for byte. `build_site.py`: `--manuscript`.
- Tests: `tests/test_preview.py` (source lookup, inbox and hook, hold expiry,
  server injection and endpoints).
- `texbreaks.py` also sets list items, the abstract and float captions line
  for line, each at the measure TeX used (width, left offset, size and
  leading as CSS variables on the block; `manuscript.js` aligns the offset
  with the text block). `texbreaks.lua` reports a list item's label and
  `\labelsep` (shown in place of the browser's marker in PDF-lines mode) and
  the `\itemindent` of list paragraphs (the abstract's first-line indent).
- A line break inside inline math no longer forces the paragraph to reflow:
  the formula's source is split after the outer-level relation or binary
  operator that ends the line (named by the recorded last glyph, chosen by
  glyph count when several match; otherwise the paragraph still reflows). A
  hidden-in-PDF-mode spacer keeps the operator's space when the text reflows.
- `manuscript.js` measures a line by its text and formula boxes, not by
  MathJax's visually hidden MathML copy, which reached past the visible
  formula and made `fit()` tighten and shrink lines that already fitted.
- Clearer reflow reasons: "not in an HTML text block" (headings, title,
  tables, bibliography) and "measure varies within the paragraph". Tests for
  captions, list items, the abstract, formula splits and a LuaLaTeX capture
  of a list label, a quotation indent and a forced break inside math.


# v0.6.0 — PDF line breaks in the HTML preprint

- Add opt-in exact line breaking (`"exact_line_breaks": true` in a paper's
  `site/site.json`, LuaLaTeX papers). `texbreaks.lua` records every line TeX
  sets while the renderer re-runs the paper's unedited source; the run's text
  is checked against the published PDF line by line. `texbreaks.py` aligns
  the lines with the rendered HTML (inline math as one token, hyphenations
  and explicit dashes handled, inline tags reopened across lines) and wraps
  each line of a body paragraph in a span. Paragraphs that cannot be matched
  exactly are left to reflow and counted.
- The stylesheet shows those lines justified in Latin Modern Roman 10 at the
  PDF's size, leading and measure when the window is wide enough, with TeX's
  interword shrink; `manuscript.js` fits the rare overfull line and offers a
  PDF/reflow toggle. Latin Modern fonts are vendored under the GUST Font
  License.
- Tests for alignment, hyphenation, dashes, inline math, display-split
  paragraphs, reflow fallbacks and (with LuaLaTeX) a real capture. 43 tests pass.

# v0.5.0 — HTML preprint companion site

- Add `tools/preprint_site/`: tex4ht manuscript rendering with PDF equation
  numbers and DOI-linked bibliography, equation-reference hover popups, and
  margin notes for implementing code, SymPy derivation checks and figure
  reproduction recipes, opened in a sliding inspector with a highlighted code
  viewer. All paper-specific settings come from the paper's `site/site.json`
  and `site/data/`; an optional `site/static/` overlays the shared assets.
- Add the `preprint-companion-site` skill and its route.
- Vendor MathJax 3.2.2, highlight.js 11.10.0 and marked 12.0.2 with their
  licenses in `static/vendor/THIRD_PARTY.md`.
- Add fixture tests for the site build, derivation-anchor failures,
  example-free papers, missing configuration, anchor checks and renderer
  helpers. 37 tests pass.

# v0.4.1 — legacy discovery-link migration

- Preserve legacy skill symlinks in runtime backups and replace only the discovery
  link, never its original skill source. Add a migration regression test.

# v0.4.0 — collaboration checkpoints and uniform harness installation

- Add scientific authority, author-correction regression, hypothesis-driven
  numerical troubleshooting, and review-cycle convergence skills.
- Add conditional shared-policy routing while preserving local scientific authority.
- Install and verify the complete shared catalog and managed instruction bridges
  with a repeatable fresh-checkout command; preserve local skill overlays.
- Use `.agents/skills` for Codex with `.codex/skills` compatibility copies.

# Changelog

## 0.3.1 — 2026-09-21

- `agentctl activate` accepts `--skill NAME` (repeatable) and `--profile NAME`
  (repeatable) to install an exact curated working set per harness, alongside
  the existing task-query route. Unknown skill or profile names fail with a
  clear error instead of silently installing nothing, and the query argument
  is now optional.
- Add regression coverage for named/profile activation and its three failure
  paths. 26 tests pass.

## 0.3.0 — 2026-09-21

- Add `manuscript-acceptance-cycle` (scope, frozen candidates, three independent
  reviewers with exact-ACCEPT counting, Foster editorial cycles, fresh re-review,
  delivery) and its review-and-deliver route. Catalog grows to 35 skills.
- Make companion-site Pages deployment a bootstrap standard: every scaffolded
  repository installs `pages.yml` pinned to the same released revision as the
  submodule; the owner still enables Pages with build type "GitHub Actions".
- Apply the standing licensing policy in the core: Apache-2.0 for code, CC BY 4.0
  for manuscripts, with `LICENSES.md` and `licenses/CC-BY-4.0.txt`.
- Container and local verification only: 24 tests pass, including routing, silent
  shadowing rejection, manuscript freeze and rename/case guards, site/link/source
  packaging, held-out prose, and session-ledger coverage. No manuscript build or
  scientific simulation is run by this release.
- Consumer adoption still requires a separate tested pin update in each paper.

## 0.2.0 — 2026-09-19

- Add 18 program, review, provenance, traceability and publication skills.
- Add a project manifest schema and standard-library conformance, read-only audit,
  manuscript-freeze, companion-site/link and immutable-source-package helpers.
- Add explicit-source session ledgers with deduplication and coverage limits,
  read-only editorial triage, and infrastructure-only paper scaffolding.
- Inherit shared routes when no local explicit route matches. Local overrides
  retain authority; consumer profiles do not need copied shared routes.
- Add immutable-action reusable workflows for conformance/process logs, sites,
  release packages and explicitly authorized manuscript builds. Frozen manifests
  prohibit manuscript builds; this release did not compile any paper.
- Test source protection, rename/case guards, schema/pin/path failures, source
  packages, held-out prose and synthetic session/commit windows.

Consumer adoption requires a separate tested pin update. Infrastructure evidence
is not scientific validation; hosted environment and licensing decisions remain
project-local and cannot be inferred from a core release.
