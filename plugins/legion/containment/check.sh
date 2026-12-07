fail() {
    echo "Legion image requires $1. Check Dockerfile.legion." >&2
    exit 1
}

if [ "$1" = prepare ]; then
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
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail 'Python 3.12 or newer on the guest PATH'
    python3 -c 'import os, pwd, sys; user = pwd.getpwuid(os.getuid()); sys.exit((user.pw_name, user.pw_uid, user.pw_dir) != ("member", 1000, "/home/member"))' \
        && [ -w /home/member ] || fail 'member at UID 1000 with a writable /home/member'
    git --version || fail 'Git on the guest PATH'
    /usr/local/bin/uv --version || fail /usr/local/bin/uv
    /opt/legion/uv/bin/python -I -B /opt/legion/guest.py check || fail 'the Legion supervisor under the member UID'
    /usr/local/bin/claude --version || fail /usr/local/bin/claude
    /usr/local/bin/codex --version || fail /usr/local/bin/codex
fi
