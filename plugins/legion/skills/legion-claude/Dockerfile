ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS base

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS installer
ARG TOOL_VERSION
ENV HOME=/root DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1
RUN set -eu; \
    apt-get update; \
    apt-get install --yes --no-install-recommends bash ca-certificates curl; \
    curl -fsSL https://claude.ai/install.sh -o /tmp/install.sh; \
    bash /tmp/install.sh "${TOOL_VERSION:-latest}"; \
    mkdir /tool; \
    cp -L /root/.local/bin/claude /tool/claude; \
    line="$(/tool/claude --version)"; \
    version="${line% (Claude Code)}"; \
    test "$line" = "$version (Claude Code)"; \
    printf '%s\n' "$version" | grep -Ex '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?'; \
    test -z "${TOOL_VERSION:-}" || test "$version" = "$TOOL_VERSION"; \
    printf '%s\n' "$version" > /tool/version; \
    printf '%s\n' claude > /tool/name

FROM base
LABEL io.legion.container.kind=tool
USER root
WORKDIR /
SHELL ["/bin/sh", "-ec"]
ENV HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN rm -rf /opt/legion-tool /usr/local/bin/claude
COPY --from=installer /tool/claude /usr/local/bin/claude
COPY --from=installer /tool/name /tool/version /opt/legion-tool/
