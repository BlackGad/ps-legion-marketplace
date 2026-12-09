ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS base

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS installer
ARG TOOL_VERSION
RUN set -eu; \
    apt-get update; \
    apt-get install --yes --no-install-recommends ca-certificates curl gzip tar; \
    case "$(uname -m)" in x86_64) arch=x86_64 ;; aarch64) arch=aarch64 ;; *) exit 1 ;; esac; \
    target="${arch}-unknown-linux-musl"; \
    case "${TOOL_VERSION:-latest}" in \
        latest) release=latest/download ;; \
        *) release="download/rust-v${TOOL_VERSION}" ;; \
    esac; \
    url="https://github.com/openai/codex/releases/${release}"; \
    archive=/tool/codex.tar.gz; \
    mkdir -p /tool/bin; \
    if status="$(curl -fsSL -w '%{http_code}' "$url/codex-package-$target.tar.gz" -o "$archive")"; then \
        tar --no-same-owner -xzf "$archive" -C /tool codex-package.json bin/codex bin/codex-code-mode-host; \
        has_exec_server="$(python3 -c 'import json, sys; print("execServer" in json.load(sys.stdin))' < /tool/codex-package.json)"; \
        if test "$has_exec_server" = True; then \
            tar --no-same-owner -xzf "$archive" -C /tool bin/codex-exec-server; \
        fi; \
    else \
        test "$?" -eq 22; \
        test "$status" = 404; \
        binary="codex-$target"; \
        curl -fsSL "$url/$binary.tar.gz" -o "$archive"; \
        tar --no-same-owner -xzf "$archive" -C /tool "$binary"; \
        mv "/tool/$binary" /tool/bin/codex; \
    fi; \
    chmod 0755 /tool/bin/*; \
    line="$(/tool/bin/codex --version)"; \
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
RUN rm -rf /opt/legion-tool /usr/local/bin/codex /usr/local/bin/codex-code-mode-host /usr/local/bin/codex-exec-server
COPY --from=installer /tool/bin/ /usr/local/bin/
COPY --from=installer /tool/name /tool/version /opt/legion-tool/
