mode=$1

fail() {
    case "$mode" in
        verify-tool) hint='Check the base requirements.' ;;
        *) hint='Check Dockerfile.legion.' ;;
    esac
    echo "Legion image requires $1. $hint" >&2
    exit 1
}

missing() {
    missing_checks="${missing_checks:+$missing_checks, }$1"
}

has_ca_bundle() {
    for bundle in "${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}" \
        /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem /etc/ssl/ca-bundle.pem; do
        [ -f "$bundle" ] && [ -r "$bundle" ] || continue
        while IFS= read -r line; do
            [ "$line" != '-----BEGIN CERTIFICATE-----' ] || return 0
        done < "$bundle"
    done
    return 1
}

check_base() {
    missing_checks=
    case "$(uname -s 2>/dev/null):$(getconf GNU_LIBC_VERSION 2>/dev/null)" in
        'Linux:glibc '*) ;;
        *) missing 'glibc Linux' ;;
    esac
    git --version >/dev/null 2>&1 || missing Git
    has_ca_bundle || missing 'CA certificates'
    /bin/sh -c ':' >/dev/null 2>&1 || missing 'POSIX shell'
    case "$(timeout --version 2>/dev/null)" in
        *'GNU coreutils'*) ;;
        *) missing 'GNU timeout' ;;
    esac
    command -v useradd >/dev/null 2>&1 || missing useradd
    if command -v getent >/dev/null 2>&1; then
        if getent passwd 1000 >/dev/null 2>&1; then
            missing 'free UID 1000'
        else
            [ "$?" -eq 2 ] || missing 'free UID 1000'
        fi
    elif [ -r /etc/passwd ]; then
        while IFS=: read -r name password uid rest; do
            if [ "$uid" = 1000 ]; then
                missing 'free UID 1000'
                break
            fi
        done < /etc/passwd
    else
        missing 'free UID 1000'
    fi
    if [ -n "$missing_checks" ]; then
        printf '%s\n' "$missing_checks"
        exit 1
    fi
}

verify_member() {
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail 'Python 3.12 or newer on the guest PATH'
    python3 -c 'import os, pwd, sys; user = pwd.getpwuid(os.getuid()); sys.exit((user.pw_name, user.pw_uid, user.pw_dir) != ("member", 1000, "/home/member"))' \
        && [ -w /home/member ] || fail 'member at UID 1000 with a writable /home/member'
    git --version || fail 'Git on the guest PATH'
    /usr/local/bin/uv --version || fail /usr/local/bin/uv
    /opt/legion/uv/bin/python -I -B /opt/legion/guest.py check || fail 'the Legion supervisor under the member UID'
}

if [ "$mode" = base ]; then
    check_base
elif [ "$mode" = verify-tool ]; then
    verify_member
    IFS= read -r tool < /opt/legion-tool/name
    IFS= read -r version < /opt/legion-tool/version
    case "$tool" in
        claude) expected="$version (Claude Code)" ;;
        codex) expected="codex-cli $version" ;;
        *) exit 1 ;;
    esac
    actual="$(timeout 10 "/usr/local/bin/$tool" --version)" && [ "$actual" = "$expected" ]
elif [ "$mode" = prepare ]; then
    git --version || fail Git
    node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 18 ? 1 : 0)' || fail 'Node.js 18 or newer'
    npm --version || fail npm
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail 'Python 3.12 or newer'
    python3 -c 'import ssl, sys; sys.exit(not ssl.create_default_context().get_ca_certs())' || fail 'CA roots'
    /usr/bin/env true || fail /usr/bin/env
    case "$(/usr/bin/timeout --version)" in
        *'GNU coreutils'*) ;;
        *) fail 'GNU timeout at /usr/bin/timeout' ;;
    esac
    command -v useradd >/dev/null || fail useradd
    [ ! -e /home/member ] || fail 'a free /home/member'
    useradd --create-home --home-dir /home/member --uid 1000 member || fail 'the free member name, UID 1000 and /home/member'
    mkdir -p /work/runs && chown 0:0 /work /work/runs && chmod 0755 /work /work/runs || fail 'root-owned /work and /work/runs'
    python3 -m venv /opt/legion/uv || fail 'Python venv with pip'
    /opt/legion/uv/bin/pip install --no-cache-dir uv 'psutil>=7,<8' 'pydantic>=2.11,<3' || fail 'uv and the Legion supervisor dependencies'
    ln -sf /opt/legion/uv/bin/uv /usr/local/bin/uv || fail '/usr/local/bin/uv'
    npm install --global --prefix /usr/local @anthropic-ai/claude-code @openai/codex || fail 'the Claude Code and Codex CLI packages'
else
    verify_member
    /usr/local/bin/claude --version || fail /usr/local/bin/claude
    /usr/local/bin/codex --version || fail /usr/local/bin/codex
fi
