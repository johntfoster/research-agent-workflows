---
name: paper-repository-bootstrapper
description: "Scaffold an explicitly approved independent paper repository with a manifest, exact shared pin, local authority and reproducibility hooks."
---

# Paper Repository Bootstrapper

1. Read the approved idea/promotion decision and intended repository authority. Record title, scope, repository URL, shared commit and publication/license choices. Do not promote an idea merely because it appears in a backlog.

2. Run `python3 .agent/shared/tools/bootstrap_project.py --destination NEW_PATH --id PROJECT_ID --repository HTTPS_URL --revision SHA --title TITLE`. The destination must not exist. The scaffold creates infrastructure only and deliberately leaves manuscript files uncreated. It writes `opencode.json` (OpenCode loads `.agent/shared/skills` and `agent_local/skills` in place), the environment files `environment.yml` and `scripts/setup-env.sh`, and a `.devcontainer/` built from them with pinned OpenCode 2.x. OpenCode is the only agent interface; no per-harness bridges are created.

3. Initialize the recorded shared submodule with Git and install tracked hooks. Add manuscript source only under a later explicit manuscript-authoring request; the current manuscript freeze takes precedence over a skeleton template.

   **Uniform paper standard** (every paper, whether bootstrapped or brought onto this core; no exceptions without the owner's explicit request). The scaffold writes the companion-site data (`site/site.json`, `site/data/equation-anchors.json`, `site/data/derivation-checks.json`, `SITE_GOAL.md`); when the manuscript is authored or an existing paper is migrated, it must meet all of:
   - **Title block:** `\usepackage{authblk}` and `.agent/shared/templates/paper/title-block.tex` verbatim except the title (co-authors appended after it); `\hypersetup{pdftitle=..., pdfauthor=...}` mirrors it.
   - **Notation macros** in the macros file named by `site.json` `macros_tex` (default `defs.tex`), loaded with `\input{defs}`; none in the `main.tex` preamble. The HTML preprint gives exactly these to MathJax.
   - **Figures:** every plot made with `texfig` (matplotlib-pgf-figures skill), committed under `figures/`, imported unscaled with `\import{figures/}{<name>.pgf}`, transparent, TeX fonts.
   - **Equations to code:** every numbered equation has an entry in `site/data/equation-anchors.json`, linked to the C++ lines that evaluate it, or `"implementations": []` with a note saying why none does.
   - **Symbolic checks:** the derivations are checked by SymPy scripts listed in `site/data/derivation-checks.json` (each check names the equation labels it proves); a SymPy script that checks no current equation is listed under `excluded` with a reason.
   - **Reproduction:** one `examples/<id>/` recipe per figure and table.
   - **Site:** `.github/workflows/pages.yml` builds the shared preprint site.

   `python3 .agent/shared/tools/preprint_site/audit_site.py` checks all of these and must report `0 failing feature(s)`; the shared CI environment workflow runs it whenever the manuscript exists, so a paper that drifts fails CI. When auditing an existing paper, report each failing item against this list rather than inferring that a local variant was intended.

4. Fill the manifest from actual local authority and the standing license scope. The scaffold installs Apache-2.0 for original code and CC BY 4.0 for original manuscripts from the shared `licensing-policy.json`; preserve third-party terms and notices. If the owner explicitly requests an exception, adjust the new scaffold’s license texts, scope, and manifest before publication. The scaffold always installs the companion-site Pages workflow (`.github/workflows/pages.yml`, pinned to the same shared revision as the submodule); keep it, and enable repository Pages with build type "GitHub Actions" so a push to the default branch deploys the site without further action. Do not defer or remove this workflow. The scaffold also installs the managed `.github/workflows/environment.yml` (container build plus shared checks; project tests go in `scripts/ci-tests.sh`). Organize content by `.agent/shared/LAYOUT.md` from the start and keep `tools/agentctl layout --check` clean; declare exceptions with reasons in the manifest's `layout` block. Label untested launch links and environments accurately. Keep paper-specific skills local with distinct names. Replace the seed `environment.yml` with the paper's real stack and lock it for linux-64 and linux-aarch64; MOOSE projects add `moose-stack.yml` and a project-owned `scripts/setup-moose.sh`.

5. Test the scaffold in a clean temporary clone, including pin initialization, hooks and manifest checks once the real manuscript exists. Confirm control-plane discovery only after the independent repository is established; record unfulfilled prerequisites.
