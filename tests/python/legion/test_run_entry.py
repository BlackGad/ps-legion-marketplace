import json
import sys
import tarfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import IO

import pytest

from legion.core import _exchange_archive as exchange
from legion.core import _lifetime
from legion.services.dispatch._contained_engine import guest_layout
from legion.services.runs._entry import (
    RunContext,
    RunLayout,
    RunRefusalError,
    run_entry,
    run_layout,
    supervise,
)
from legion.services.runs import _named_run
from legion.services.runs._named_run import Launch, MemberCommand

if sys.platform == "win32":
    import _winapi

TOKEN = "0123456789abcdef" * 2
COMMIT = "a" * 40
LAUNCH = Launch(args=[], stdin=False, mode="review", author=("Fixture", "fixture@example.invalid"))


@pytest.mark.parametrize("base", [Path("native"), PurePosixPath("/worker/runs"), PureWindowsPath("D:/Worker Home/runs")])
def test_layout_preserves_path_flavor(base: Path | PurePosixPath | PureWindowsPath) -> None:
    directory = base / TOKEN
    layout = run_layout(base, TOKEN)
    assert layout == RunLayout(directory, directory / "repo", directory / "brief.md", directory / "inbox", directory / "out", directory / "out/report.md")
    assert type(layout.directory) is type(base)


def test_guest_layout_uses_container_run_base() -> None:
    assert guest_layout(TOKEN) == run_layout(PurePosixPath("/work/runs"), TOKEN)


@pytest.fixture
def context(tmp_path: Path) -> RunContext:
    @contextmanager
    def member_scope(_directory: Path, principal: str) -> Iterator[Callable[[Launch], MemberCommand]]:
        if principal == "missing":
            raise RunRefusalError("account missing is not set up")
        yield lambda launch: MemberCommand("codex", ["fixture", *launch.args], {})

    return RunContext(tmp_path / "private" / "runs", tmp_path, lambda token, principal: (["fixture", token, principal], {}), member_scope)


def call(context: RunContext, verb: str, *operands: str, token: str = TOKEN, source: bytes = b"") -> bytes:
    target = BytesIO()
    run_entry(context, verb, token, operands, BytesIO(source), target)
    return target.getvalue()


def archive_bytes(files: dict[str, bytes]) -> bytes:
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w|") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, BytesIO(data))
    return stream.getvalue()


@pytest.mark.parametrize("token", ["", TOKEN.upper(), TOKEN + "\n", "../" + TOKEN, TOKEN[:-1]])
def test_invalid_token_is_refused(context: RunContext, token: str) -> None:
    with pytest.raises(RunRefusalError, match="token"):
        run_layout(context.base, token)
    with pytest.raises(RunRefusalError, match="token"):
        call(context, "stage", COMMIT, token=token)
    assert not context.base.parent.exists()


@pytest.mark.parametrize(("verb", "operands"), [("supervise", ("account",)), ("stage", ()), ("start", ("one", "two")), ("discard", ("extra",))])
def test_invalid_verb_and_arity_are_refused(context: RunContext, verb: str, operands: tuple[str, ...]) -> None:
    with pytest.raises(RunRefusalError, match="verb or operands"):
        call(context, verb, *operands)
    assert not context.base.parent.exists()


def test_entry_refuses_a_link_above_the_run_base(context: RunContext, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(context.base.parent))
    else:
        context.base.parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RunRefusalError, match="run path contains a link"):
        call(context, "stage", COMMIT)
    assert list(outside.iterdir()) == []


def test_run_verbs_stage_start_once_and_discard_idempotently(context: RunContext, monkeypatch: pytest.MonkeyPatch) -> None:
    def git(repo: Path, verb: str, *_args: str, **_kwargs: object) -> None:
        if verb == "init":
            (repo / ".git").mkdir()

    launches = []

    def spawn(command: list[str], *, env: dict[str, str]) -> None:
        launches.append((command, env))

    monkeypatch.setattr(exchange, "git", git)
    monkeypatch.setattr(_lifetime, "start_detached", spawn)
    inputs = archive_bytes({"brief.md": b"task", "input.pack": b"fixture", "launch.json": LAUNCH.model_dump_json().encode()})
    assert call(context, "state") == b"absent\n"
    assert call(context, "stage", COMMIT, source=inputs) == b"staged\n"
    assert call(context, "state") == b"staged\n"
    with pytest.raises(RunRefusalError, match="run folder already exists"):
        call(context, "stage", COMMIT, source=inputs)
    assert call(context, "start", "account") == b"started\n"
    with pytest.raises(RunRefusalError, match="already started"):
        call(context, "start", "account")
    assert launches == [(["fixture", TOKEN, "account"], {})]
    assert call(context, "discard") == b"discarded\n"
    assert call(context, "discard") == b"skip: worker run (already done)\n"


def test_progress_and_result_are_framed_as_binary(context: RunContext) -> None:
    root = Path(run_layout(context.base, TOKEN).directory)
    result = root / "result"
    result.mkdir(parents=True)
    (root / "progress.log").write_bytes(b"x" * exchange.PROGRESS_BYTES + b"\xff\r\n")
    assert call(context, "progress") == b"skipped 3 bytes\n" + b"x" * (exchange.PROGRESS_BYTES - 3) + b"\xef\xbf\xbd\r\n"
    files = {"stdout.tail": b"\x00\xff", "result.json": b"{}"}
    for name, data in files.items():
        (result / name).write_bytes(data)
    assert call(context, "stop") == b"sealed\n"
    assert call(context, "result") == archive_bytes(files)


@pytest.mark.parametrize("stopped", [False, True])
def test_supervisor_seals_lookup_refusal_unless_stop_is_pending(context: RunContext, stopped: bool) -> None:
    layout = run_layout(context.base, TOKEN)
    root = Path(layout.directory)
    Path(layout.repo).mkdir(parents=True)
    Path(layout.brief).write_bytes(b"task")
    (root / "launch.json").write_text(LAUNCH.model_dump_json(), encoding="utf-8")
    (root / "staged").write_text(COMMIT, encoding="ascii")
    if stopped:
        (root / "stop").touch()
    supervise(context, TOKEN, "missing")
    assert call(context, "state") == b"finished\n"
    result = root / "result"
    assert json.loads((result / "result.json").read_text(encoding="utf-8"))["stopped"] is stopped
    if stopped:
        assert not (result / "stderr.tail").exists()
    else:
        assert (result / "stderr.tail").read_bytes() == b"account missing is not set up\n"


@pytest.mark.parametrize(
    ("stop_at", "exit_at", "expected_polls"),
    [(None, 6, [0, 4, 8]), (5, None, [0, 4, 5]), (5, 5, [0, 4, 5])],
    ids=["exit", "stop-between-polls", "exit-with-stop"],
)
def test_macos_supervisor_paces_polls_during_continuous_output(context: RunContext, monkeypatch: pytest.MonkeyPatch, stop_at: int | None, exit_at: int | None, expected_polls: list[int]) -> None:
    layout = run_layout(context.base, TOKEN)
    root = Path(layout.directory)
    Path(layout.repo).mkdir(parents=True)
    Path(layout.brief).write_bytes(b"task")
    (root / "launch.json").write_text(LAUNCH.model_dump_json(), encoding="utf-8")
    (root / "staged").write_text(COMMIT, encoding="ascii")
    progress = root / "progress.log"
    stdout_chunk = b"o" * (exchange.PROGRESS_BYTES - 1) + b"\n"
    stderr_chunk = b"e" * (exchange.PROGRESS_BYTES - 1) + b"\n"
    batch = stdout_chunk + stderr_chunk
    batches = 10
    tick = _named_run.POLL_SECONDS / 4
    polls: list[float] = []
    live_output: list[bytes] = []

    def monotonic() -> float:
        # Advance once per pair of chunks copied, regardless of clock reads.
        copied = progress.stat().st_size // len(batch)
        if copied == stop_at:
            (root / "stop").touch()
        return copied * tick

    def poll() -> int | None:
        now = monotonic()
        polls.append(now)
        return 3 if exit_at is not None and now >= exit_at * tick else None

    @contextmanager
    def own(_command: list[str], *, stdout: IO[bytes], stderr: IO[bytes], **_kwargs: object) -> Iterator[SimpleNamespace]:
        stdout.write(stdout_chunk * batches)
        stderr.write(stderr_chunk * batches)
        yield SimpleNamespace(poll=poll)

    def confirm(_owned: SimpleNamespace) -> bool:
        live_output.append(progress.read_bytes())
        return True

    monkeypatch.setattr(_named_run, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(_named_run, "time", SimpleNamespace(monotonic=monotonic, sleep=lambda _seconds: pytest.fail("output was still available")))
    monkeypatch.setattr(_lifetime, "own", own)
    monkeypatch.setattr(_lifetime, "end_and_confirm", confirm)

    supervise(context, TOKEN, "codex")

    assert polls == [count * tick for count in expected_polls]
    copied = expected_polls[-1]
    assert live_output == [batch * copied]
    assert progress.read_bytes() == batch * copied + stdout_chunk * (batches - copied) + stderr_chunk * (batches - copied)
    result = json.loads((root / "result/result.json").read_text(encoding="utf-8"))
    assert (result["exit"], result["stopped"]) == (3 if exit_at is not None else None, stop_at is not None)
