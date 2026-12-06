# Legion builds this image locally for Contained members.
# The base image is pinned by the manifest digest of its tag (docker buildx imagetools inspect python:3.12-slim-bookworm).
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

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
COPY guest.py /opt/legion/guest.py
RUN mkdir -p /work/runs

LABEL devcontainer.metadata='[{"remoteUser": "member"}]'
USER member
WORKDIR /work
