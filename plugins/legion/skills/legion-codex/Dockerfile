ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS base

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS installer
ARG TOOL_VERSION
RUN set -eu; \
    apt-get update; \
    apt-get install --yes --no-install-recommends ca-certificates curl gzip tar; \
    case "$(uname -m)" in x86_64) arch=x86_64 ;; aarch64) arch=aarch64 ;; *) exit 1 ;; esac; \
    binary="codex-${arch}-unknown-linux-musl"; \
    case "${TOOL_VERSION:-latest}" in \
        latest) release=latest/download ;; \
        *) release="download/rust-v${TOOL_VERSION}" ;; \
    esac; \
    curl -fsSL "https://github.com/openai/codex/releases/${release}/${binary}.tar.gz" -o /tmp/codex.tar.gz; \
    mkdir /tool; \
    tar --no-same-owner -xzf /tmp/codex.tar.gz -C /tool "$binary"; \
    mv "/tool/$binary" /tool/codex; \
    chmod 0755 /tool/codex; \
    line="$(/tool/codex --version)"; \
    version="${line#codex-cli }"; \
    test "$line" = "codex-cli $version"; \
    printf '%s\n' "$version" | grep -Ex '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?'; \
    test -z "${TOOL_VERSION:-}" || test "$version" = "$TOOL_VERSION"; \
    printf '%s\n' "$version" > /tool/version; \
    printf '%s\n' codex > /tool/name

FROM base
LABEL io.legion.container.kind=tool
USER root
WORKDIR /
SHELL ["/bin/sh", "-ec"]
ENV HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN rm -rf /opt/legion-tool /usr/local/bin/codex
COPY --from=installer /tool/codex /usr/local/bin/codex
COPY --from=installer /tool/name /tool/version /opt/legion-tool/
