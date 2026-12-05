# The image Contained members run in. Legion builds it locally on first use; nothing is published.
# The base image is pinned by digest. The digest below is a placeholder that no engine can resolve: replace it with the
# manifest digest of this tag (docker buildx imagetools inspect python:3.12-slim-bookworm) before the first build.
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

# The member skills, session-start hooks and the code they import sit together at a path that exists inside the container.
# The hooks are registered into a guest account when its plugin is installed there (see the qualification notes).
COPY --from=plugin skills /opt/legion/plugin/skills
COPY --from=plugin hooks /opt/legion/plugin/hooks
COPY --from=plugin plugin.json /opt/legion/plugin/plugin.json
COPY --from=legion . /opt/legion/plugin/src/legion

LABEL devcontainer.metadata='[{"remoteUser": "member"}]'
USER member
WORKDIR /work
