# Opt-in Linux Docker qualification. See the playground README.
import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from dispatch_fakes import reserve
from play import docker, docker_mode
from test_contained import configure_guest
from test_dispatch import SESSION, DispatchBench, git
from test_toolchains import commit_recipe

from legion.services.dispatch import Request, _contained, _journal, start, wait
from legion.services.dispatch.toolchains import approved_toolchain, lock_toolchain

pytest_plugins = ("test_dispatch",)

MEMBER = """#!/bin/sh
set -eu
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


def test_real_linux_fresh_containers(dispatch: DispatchBench, tmp_path: Path) -> None:
    if shutil.which("docker") is None or docker_mode() != "linux":
        pytest.skip("requires a reachable Linux Docker engine")
    if shutil.which("devcontainer") is None:
        pytest.skip("requires the installed Dev Container CLI")
    if not (base := os.environ.get("LEGION_PLAY_MEMBER_IMAGE")):
        pytest.skip("set LEGION_PLAY_MEMBER_IMAGE to the local stock member image built from this checkout")
    agent = configure_guest(dispatch, tool="codex")
    attachment = tmp_path / "input.txt"
    attachment.write_text("read-only input\n", encoding="utf-8")
    nonce = uuid4().hex
    tag = f"legion-playground:contained-{nonce}"
    # The disposable repo's unique recipe gives the fixture an admission tag
    # without replacing the stock tag that other dispatches may be using.
    stock = (_contained.DEFINITION / _contained.RECIPE).read_bytes()
    commit_recipe(dispatch.repo, stock + f"\n# Playground fixture {nonce}\n".encode())
    lock_toolchain(dispatch.repo, dispatch.home)
    recipe = approved_toolchain(dispatch.repo, dispatch.home, dispatch.worktree)
    assert recipe is not None
    image = fixture_image(tmp_path / "image", base, tag)
    tags = [tag]

    def record_fixture(expected_tag: str, endpoint: str, engine: str) -> str:
        docker("--host", endpoint, "image", "tag", image, expected_tag)
        tags.append(expected_tag)
        assert reserve(dispatch.home, "fixture-image", claim_seconds=0, launch={"tag": expected_tag, "endpoint": endpoint, "engine": engine, "image": image})
        return image

    try:
        selected = _contained.preflight(recipe=recipe, previous=record_fixture)
        assert selected.image == image
        containers = []
        since = datetime.now(UTC).isoformat()
        for phase in ("first", "second"):
            args = dispatch.arguments(phase, account=agent.id, attachments=[attachment] if phase == "first" else [])
            started = monotonic()
            start(dispatch.home, Request.model_validate(args), codex_thread=SESSION)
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
        docker("image", "rm", *tags)
