# Opt-in Linux Docker qualification. See the playground README.
import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from play import docker, docker_mode
from test_contained import configure_guest
from test_dispatch import SESSION, DispatchBench, git

from legion.services.dispatch import Request, _contained, _journal, start, wait

pytest_plugins = ("test_dispatch",)

MEMBER = """#!/bin/sh
set -eu
if [ "${1:-}" = app-server ]; then exit 1; fi
test "$(id -u)" = 1000
test "$(stat -c %a "$HOME" "$TMPDIR")" = "$(printf '700\n700')"
test "$HOME" = "${LEGION_TASK%/*}/home"
test "$TMPDIR" = "${LEGION_TASK%/*}/tmp"
for dir in . ../out "$HOME" "$TMPDIR"; do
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
ln -s "$CODEX_HOME" "$HOME/account-link"
mkdir -m 1777 "$TMPDIR/sticky"
touch "$TMPDIR/sticky/member-file"
printf '#!/bin/sh\nprintf executable' > ./fixture.sh
chmod 700 ./fixture.sh
test "$(./fixture.sh)" = executable
git commit --quiet --allow-empty -m "fixture $phase"
printf '%s\n' "$phase" > ../out/report.md
chmod 000 "$HOME" "$TMPDIR"
sleep 10 </dev/null >/dev/null 2>&1 &
"""


def fixture_image(context: Path, base: str, tag: str) -> str:
    docker("image", "inspect", base)
    context.mkdir()
    (context / "member").write_bytes(MEMBER.encode())
    (context / "Dockerfile").write_text(
        "ARG BASE\nFROM ${BASE}\nUSER root\n"
        "COPY --chmod=755 member /opt/legion/fixture-member\n"
        "RUN ln -sf /opt/legion/fixture-member /usr/local/bin/codex\n"
        f"LABEL org.legion.playground.fixture={tag}\nUSER member\n",
        encoding="utf-8",
    )
    docker("build", "--network=none", "--build-arg", f"BASE={base}", "--tag", tag, str(context))
    return docker("image", "inspect", "--format", "{{.Id}}", tag)


def test_real_linux_container_reuse(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("docker") is None or docker_mode() != "linux":
        pytest.skip("requires a reachable Linux Docker engine")
    if shutil.which("devcontainer") is None:
        pytest.skip("requires the installed Dev Container CLI")
    if not (base := os.environ.get("LEGION_PLAY_MEMBER_IMAGE")):
        pytest.skip("set LEGION_PLAY_MEMBER_IMAGE to the local stock member image built from this checkout")
    agent = configure_guest(dispatch, tool="codex")
    attachment = tmp_path / "input.txt"
    attachment.write_text("read-only input\n", encoding="utf-8")
    tag = f"legion-playground:contained-{uuid4().hex}"
    image = fixture_image(tmp_path / "image", base, tag)
    monkeypatch.setattr(_contained, "_build", lambda *_args, **_kwargs: image)
    container = None
    try:
        for phase in ("first", "second"):
            args = dispatch.arguments(phase, account=agent.id, attachments=[attachment] if phase == "first" else [])
            start(dispatch.home, Request.model_validate(args), codex_thread=SESSION)
            result = wait(dispatch.home, phase, timeout=180)
            assert result.code == 0, result.lines
            row = _journal.get(dispatch.home, phase)
            assert row is not None
            launch = json.loads(row["launch"])
            assert launch["container_idle"]
            container = container or launch["container_id"]
            assert launch["container_id"] == container
            status = docker("inspect", "--format", "{{.State.Status}}", container)
            assert status == "exited"
            assert git(dispatch.worktree, "log", "-1", "--format=%s") == f"fixture {phase}"
            assert (dispatch.temp / f"{phase}.md").read_text(encoding="utf-8") == f"{phase}\n"
            print(f"{phase}: {container} {status}; report and commit collected")
        assert (Path(agent.config_dir) / "account-marker").read_text(encoding="utf-8") == "retained"
        until = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
        events = docker("events", "--since", "15m", "--until", until, "--filter", f"container={container}", "--format", "{{.Action}}")
        assert [action for action in events.splitlines() if action in {"start", "stop"}] == ["start", "stop", "start", "stop"]
        assert _journal.stop_idle_container(dispatch.home, "second") == "stopped: idle Contained container for dispatch second"
    finally:
        for owned in docker("ps", "--all", "--quiet", "--filter", f"ancestor={image}").splitlines():
            docker("rm", "--force", owned)
        docker("image", "rm", tag)
