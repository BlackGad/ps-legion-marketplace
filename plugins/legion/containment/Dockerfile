# The image Contained members run in. Legion builds it locally on first use; nothing is published.
# The base image is pinned by digest. Replace the digest with the current digest of this tag when you update the base.
FROM python:3.12-slim-bookworm@sha256:0000000000000000000000000000000000000000000000000000000000000000

RUN apt-get update \
    && apt-get install --no-install-recommends --yes ca-certificates git nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# Both coding tools stay on the versions installed here: self-updates are off.
RUN pip install --no-cache-dir uv \
    && npm install --global @anthropic-ai/claude-code @openai/codex \
    && useradd --create-home --uid 1000 member
ENV DISABLE_AUTOUPDATER=1 \
    DISABLE_TELEMETRY=1

# The member skills and hooks live at a path that exists inside the container.
COPY --from=plugin skills /opt/legion/plugin/skills

LABEL devcontainer.metadata='[{"remoteUser": "member"}]'
USER member
WORKDIR /work
