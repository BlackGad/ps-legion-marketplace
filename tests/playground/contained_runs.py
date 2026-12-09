# Opt-in Linux Docker qualification. See the playground README.
import json
import shlex
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

import pytest
from play import docker, docker_mode
from test_contained import configure_guest
from test_dispatch import DispatchBench, git

from legion.services.dispatch import _contained, _journal, wait

pytest_plugins = ("test_dispatch",)

MEMBER = """#!/bin/sh
set -eu
if [ "${1:-}" = --version ]; then
    printf 'codex-cli %s\n' "$(cat /opt/legion-tool/version)"
    exit 0
fi
if [ "${1:-}" = app-server ]; then exit 1; fi
test "$(id -u)" = 1000
test "$(stat -c %a "$HOME" "$TMPDIR")" = "$(printf '700\n700')"
test "$HOME" = "${LEGION_TASK%/*}/home"
test "$TMPDIR" = "${LEGION_TASK%/*}/tmp"
for dir in . ../out "$HOME" "$TMPDIR" /home/member /tmp /var/tmp; do
    test ! -e "$dir/private-marker"
    touch "$dir/private-marker"
done
if [ -f "$CODEX_HOME/account-marker" ]; then
    test "$(cat "$CODEX_HOME/account-marker")" = retained
    test ! -e ../inbox
    phase=second
else
    test -f ../inbox/input.txt
    printf retained > "$CODEX_HOME/account-marker"
    phase=first
fi
printf '#!/bin/sh\nprintf executable' > ./fixture.sh
chmod 700 ./fixture.sh
test "$(./fixture.sh)" = executable
git commit --quiet --allow-empty -m "fixture $phase"
printf '%s\n' "$phase" > ../out/report.md
sleep 10 </dev/null >/dev/null 2>&1 &
"""


def fixture_installer(path: Path) -> Path:
    # The installer context contains only its Dockerfile. Embed the fake tool in a RUN instruction.
    install = (
        "mkdir -p /opt/legion-tool && printf '%s\\n' codex > /opt/legion-tool/name "
        "&& printf '%s\\n' 1.0.0 > /opt/legion-tool/version "
        f"&& printf '%s' {shlex.quote(MEMBER)} > /usr/local/bin/codex && chmod 755 /usr/local/bin/codex"
    )
    path.write_text(
        "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\nUSER root\n" + f"RUN {json.dumps(['/bin/sh', '-ec', install])}\n",
        encoding="utf-8",
    )
    return path


def test_real_linux_fresh_containers(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("docker") is None or docker_mode() != "linux":
        pytest.skip("requires a reachable Linux Docker engine")
    if shutil.which("devcontainer") is None:
        pytest.skip("requires the installed Dev Container CLI")
    agent = configure_guest(dispatch, tool="codex")
    attachment = tmp_path / "input.txt"
    attachment.write_text("read-only input\n", encoding="utf-8")
    installer = fixture_installer(tmp_path / "Dockerfile")
    monkeypatch.setattr(_contained, "tool_dockerfile", lambda _tool: installer)
    monkeypatch.setattr(_contained, "host_tool_version", lambda _tool: None)
    image = _contained.preflight(home=dispatch.home, tool=agent.tool).image

    try:
        containers = []
        since = datetime.now(UTC).isoformat()
        for phase in ("first", "second"):
            started = monotonic()
            dispatch.admit(phase, account=agent.id, attachments=[attachment] if phase == "first" else [])
            result = wait(dispatch.home, phase, timeout=180)
            elapsed = monotonic() - started
            assert result.code == 0, result.lines
            row = _journal.get(dispatch.home, phase)
            assert row is not None
            launch = json.loads(row["launch"])
            assert launch["image"] == image
            assert not launch.get("container_pending")
            container = launch["container_id"]
            assert container not in containers
            containers.append(container)
            assert not docker("ps", "--all", "--quiet", "--filter", f"id={container}")
            assert git(dispatch.worktree, "log", "-1", "--format=%s") == f"fixture {phase}"
            assert (dispatch.temp / f"{phase}.md").read_text(encoding="utf-8") == f"{phase}\n"
            print(f"{phase}: {elapsed:.2f} s; {container} removed; report and commit collected")
        assert (Path(agent.config_dir) / "account-marker").read_text(encoding="utf-8") == "retained"
        until = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
        for container in containers:
            events = docker("events", "--since", since, "--until", until, "--filter", f"container={container}", "--format", "{{.Action}}")
            assert [action for action in events.splitlines() if action in {"start", "stop", "destroy"}] == ["start", "stop", "destroy"]
    finally:
        for owned in docker("ps", "--all", "--quiet", "--filter", f"ancestor={image}").splitlines():
            docker("rm", "--force", owned)
        docker("image", "rm", image)
