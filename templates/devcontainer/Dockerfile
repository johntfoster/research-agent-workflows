# Development container built from this repository's own environment files
# (environment.yml [+ conda-lock.yml], moose-stack.yml, scripts/setup-env.sh) plus a
# pinned OpenCode 2.x CLI. Generated from .agent/shared/templates/devcontainer
# (research-agent-workflows); refresh with
#   python3 .agent/shared/tools/install_devcontainer.py --force
FROM mcr.microsoft.com/devcontainers/base:ubuntu-24.04@sha256:d94c97dd9cacf183d0a6fd12a8e87b526e9e928307674ae9c94139139c0c6eae

ARG OPENCODE_VERSION=2.6.5

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git iproute2 python3 python3-venv poppler-utils \
      latexmk texlive-luatex texlive-latex-extra texlive-bibtex-extra texlive-science \
      texlive-fonts-recommended biber \
    && rm -rf /var/lib/apt/lists/*

COPY .devcontainer/install-opencode.sh /tmp/install-opencode.sh
RUN bash /tmp/install-opencode.sh "$OPENCODE_VERSION" /usr/local/bin && rm /tmp/install-opencode.sh

# Fixed paths keep the environment valid wherever the checkout is mounted.
RUN mkdir -p /opt/research-env/src/scripts && chown -R vscode:vscode /opt/research-env
USER vscode
# Optional files use a one-character glob so a missing file is not an error.
COPY --chown=vscode:vscode environment.ym[l] conda-lock.ym[l] moose-stack.ym[l] requirements.tx[t] /opt/research-env/src/
COPY --chown=vscode:vscode scripts/setup-env.sh scripts/setup-moose.s[h] /opt/research-env/src/scripts/
RUN RESEARCH_ENV_PREFIX=/opt/research-env/env MINIFORGE_ROOT=/opt/research-env/miniforge \
      bash /opt/research-env/src/scripts/setup-env.sh /opt/research-env/src \
    && (test ! -x /opt/research-env/miniforge/bin/conda || /opt/research-env/miniforge/bin/conda clean --all --yes)
ENV PATH="/opt/research-env/env/bin:/opt/research-env/miniforge/bin:${PATH}" \
    OPENCODE_DISABLE_AUTOUPDATE=1
