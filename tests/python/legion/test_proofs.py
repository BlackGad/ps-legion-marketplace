# The proofs that use a function: what they leave behind and what the owner sees.
import json
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run
from legion.core._run import RunResult
from legion.reports import _proofs
from legion.services.post.letters import (
    InboxRequest,
    Mailbox,
    PostError,
    PostServices,
)
from legion.services.status._models import Proof, ServiceReading, ServiceStatus
from post_fixtures import open_test_post
from test_post import send, storage

PROOFS = [Proof(name="Post", works=True), Proof(name="Start hook", works=False, problem="uv was not found", fix="Run `legion install`")]


def fake_proofs(_home: Path, _command: str) -> list[Proof]:
    return PROOFS


def left_behind(post: PostServices, home: Path) -> list[object]:
    with post.index.connection() as db:
        rows = [db.execute(query).fetchone()[0] for query in ("SELECT count(*) FROM letters", "SELECT count(*) FROM receipts", "SELECT count(*) FROM entries")]
    return [*rows, post.inbox.list(InboxRequest(action="all")).letters, list(storage(home).glob("pack-*")), list(storage(home).glob("stage-*"))]


NOTHING: list[object] = [0, 0, 0, [], [], []]


def test_nobody_sees_the_test_letter_while_it_is_being_proved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        files = type(post.letters._files)
        read = files.manifest
        seen: list[object] = []

        # The proof reads its pack inside its write. Another reader looks at the store at that moment.
        def look_then_read(self: Any, letter_id: str, digest: str) -> object:
            with post.index.connection() as db:
                seen.append(db.execute("SELECT count(*) FROM letters").fetchone()[0])
            seen.append(post.inbox.list(InboxRequest(action="all")).letters)
            return read(self, letter_id, digest)

        monkeypatch.setattr(files, "manifest", look_then_read)
        post.letters.prove()
        assert seen == [0, []]
        assert left_behind(post, tmp_path) == NOTHING


def test_a_proof_that_fails_in_the_middle_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:

        def fail(*_args: object) -> None:
            raise PostError("damaged")

        monkeypatch.setattr(type(post.letters._files), "manifest", fail)
        with pytest.raises(PostError, match="damaged"):
            post.letters.prove()
        assert left_behind(post, tmp_path) == NOTHING


def test_two_proofs_at_once_both_work_and_keep_other_letters(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        kept = send(post, destination=Mailbox(guardian="keeper"))
        with ThreadPoolExecutor(2) as workers:
            for proof in [workers.submit(post.letters.prove) for _ in range(6)]:
                proof.result()
        assert [row.letter_id for row in post.inbox.list(InboxRequest(action="all")).letters] == [kept]
        assert [folder.name for folder in storage(tmp_path).glob("pack-*")] == [f"pack-{kept}"]


def test_the_next_start_removes_the_pack_of_a_killed_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post, monkeypatch.context() as killed:
        killed.setattr(type(post.letters._files), "release", lambda *_: None)
        post.letters.prove()
        assert list(storage(tmp_path).glob("pack-*"))
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        assert left_behind(post, tmp_path) == NOTHING


class Service:
    def __init__(self, *readings: ServiceReading, refuses: bool = False) -> None:
        self.readings = list(readings)
        self.refuses = refuses
        self.sent = 0

    def read(self, _home: Path) -> ServiceReading:
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]

    def client(self, _http: object, _home: Path) -> "Service":
        return self

    @contextmanager
    def request(self, _method: str, _path: str) -> Iterator[None]:
        self.sent += 1
        if self.refuses:
            raise PostError(f"Post is unavailable in {Path.home()}")
        yield


def reading(state: str, *, running: str | None = None, post: bool = True) -> ServiceReading:
    return ServiceReading(service=ServiceStatus.model_validate({"state": state, "version": running}), post_available=post)


def post_proof(monkeypatch: pytest.MonkeyPatch, service: Service, home: Path) -> Proof:
    monkeypatch.setattr(_proofs, "read_service", service.read)
    monkeypatch.setattr(_proofs, "PostClient", service.client)
    monkeypatch.setattr(_proofs, "POST_SECONDS", 0.5)
    return _proofs.post_proof(home, "legion")


def test_the_post_proof_waits_for_a_starting_service_and_sends_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = Service(reading("unknown"), reading("stopped"), reading("running"))
    assert post_proof(monkeypatch, service, tmp_path) == Proof(name="Post", works=True)
    assert service.sent == 1


@pytest.mark.parametrize(
    ("service", "problem", "fix"),
    [
        (Service(reading("stopped")), "The Legion service is not running", "Run `legion install`"),
        (Service(reading("unavailable")), "The Legion service is not running and cannot start at login here", "Start it in a terminal with the installed command"),
        (Service(reading("unknown")), "The Legion service does not answer", "Try again with `legion status --test`"),
        (Service(reading("running", post=False), refuses=True), "The service reports that Post is unavailable", "Run `legion status` to see why"),
        (Service(reading("running"), refuses=True), "The service could not write and read a test letter", "Try again with `legion status --test`"),
        (
            Service(reading("running", running="0.1.0"), refuses=True),
            f"Legion {version('legion')} is installed, but the service is still running 0.1.0",
            "Run `legion service register`",
        ),
    ],
    ids=["stopped", "no-login-start", "silent", "unavailable", "refused", "older"],
)
def test_the_post_proof_names_the_step_that_helps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: Service, problem: str, fix: str) -> None:
    assert post_proof(monkeypatch, service, tmp_path) == Proof(name="Post", works=False, problem=problem, fix=fix)
    assert service.sent <= 1


def test_a_missing_uv_gives_the_install_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda *_args, **_options: None)
    proof = _proofs.hook_proof("legion")
    assert (proof.works, proof.problem) == (False, "uv was not found")
    assert proof.fix is not None
    assert proof.fix.startswith("Run the install line `")
    assert ("install.ps1" if sys.platform == "win32" else "install.sh") in proof.fix


@pytest.mark.parametrize("answer", ["start overseer, session other.", "legion: you are a legion member.", ""])
def test_the_hook_proof_needs_the_answer_for_its_own_session(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    monkeypatch.setattr(_proofs, "run_command", lambda *_args, **_options: RunResult(exit_code=0, output=answer, error="", timed_out=False))
    assert _proofs.hook_proof("legion") == Proof(name="Start hook", works=False, problem="The start hook did not give the expected answer", fix="Run `legion install`")


def test_an_unexpected_error_shows_no_text_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_options: object) -> None:
        raise OSError(f"cannot run {tmp_path}")

    monkeypatch.setattr(_proofs, "run_command", fail)
    assert _proofs.hook_proof("legion") == Proof(name="Start hook", works=False, problem="The test could not run", fix="Try again with `legion status --test`")


def test_a_command_that_new_terminals_cannot_find_is_said_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_proofs, "command_path", lambda: None)
    assert _proofs.tools_proof("legion") == Proof(name="Legion's tools", works=False, problem="New terminals cannot find the Legion command, so its tools were not tested", fix="Run `legion install`")


def test_status_shows_one_line_for_each_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    monkeypatch.setattr(_proofs, "run_proofs", fake_proofs)
    assert run(["--home", str(tmp_path), "status", "--test", "--width", "200"]) == 0
    output = capsys.readouterr().out
    assert "Post: works" in output
    assert "Start hook: uv was not found. Run `legion install`." in output
    assert run(["--home", str(tmp_path), "status", "--test", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["proofs"] == [proof.model_dump() for proof in PROOFS]


def test_status_runs_no_proof_unless_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    monkeypatch.setattr(_proofs, "run_proofs", lambda *_: pytest.fail("a proof ran"))
    assert run(["--home", str(tmp_path), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["proofs"] == []
