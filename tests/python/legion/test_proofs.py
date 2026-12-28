# The proofs that use a function: what they leave behind and what the owner sees.
import json
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
import pytest
from cli_runner import run
from legion.core._run import RunResult
from legion.host._post_client import PostClient
from legion.reports import _proofs
from legion.services.installation._uv_tool import bootstrap_recovery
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
        module = sys.modules[type(post.letters).__module__]
        insert = module.insert_letter
        seen: list[object] = []

        # Another reader looks at the store while the proof's row is written.
        def insert_then_look(db: Any, **values: Any) -> None:
            insert(db, **values)
            with post.index.connection() as other:
                seen.append(other.execute("SELECT count(*) FROM letters").fetchone()[0])
            seen.append(post.inbox.list(InboxRequest(action="all")).letters)

        monkeypatch.setattr(module, "insert_letter", insert_then_look)
        post.letters.prove()
        assert seen == [0, []]
        assert left_behind(post, tmp_path) == NOTHING


def test_the_pack_is_read_while_other_writes_are_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        files = type(post.letters._files)
        read = files.manifest
        written: list[str] = []

        def write_then_read(self: Any, letter_id: str, digest: str) -> object:
            written.append(send(post, destination=Mailbox(guardian="keeper")))
            return read(self, letter_id, digest)

        monkeypatch.setattr(files, "manifest", write_then_read)
        post.letters.prove()
        assert [row.letter_id for row in post.inbox.list(InboxRequest(action="all")).letters] == written


def test_a_proof_that_fails_during_publication_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        files = type(post.letters._files)
        publish = files.publish

        def publish_then_fail(self: Any, stage: Path, letter_id: str) -> None:
            publish(self, stage, letter_id)
            raise OSError("sync")

        monkeypatch.setattr(files, "publish", publish_then_fail)
        with pytest.raises(PostError):
            post.letters.prove()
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
    def __init__(self, *readings: ServiceReading, refuses: bool = False, fails: Exception | None = None) -> None:
        self.readings = list(readings)
        self.fails = PostError(f"Post is unavailable in {Path.home()}") if refuses else fails
        self.sent = 0

    def read(self, _home: Path) -> ServiceReading:
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]

    def client(self, _http: object, _home: Path) -> "Service":
        return self

    @contextmanager
    def request(self, _method: str, _path: str) -> Iterator[None]:
        self.sent += 1
        try:
            if self.fails:
                raise self.fails
            yield
        except httpx.TimeoutException:
            raise PostError("Post did not answer.") from None


def reading(state: str, *, running: str | None = None, post: bool = True) -> ServiceReading:
    return ServiceReading(service=ServiceStatus.model_validate({"state": state, "version": running}), post_available=post)


def post_proof(monkeypatch: pytest.MonkeyPatch, service: Service, home: Path, *, seconds: float = 0.5) -> Proof:
    monkeypatch.setattr(_proofs, "read_service", service.read)
    monkeypatch.setattr(_proofs, "PostClient", service.client)
    monkeypatch.setattr(_proofs, "POST_SECONDS", seconds)
    return _proofs.post_proof(home, "legion")


def test_the_post_proof_waits_for_a_starting_service_and_sends_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = Service(reading("unknown"), reading("stopped"), reading("running"))
    assert post_proof(monkeypatch, service, tmp_path, seconds=30) == Proof(name="Post", works=True)
    assert service.sent == 1


@pytest.mark.parametrize(
    ("service", "problem", "fix"),
    [
        (Service(reading("stopped")), "The Legion service is not running", "Run `legion install`"),
        (Service(reading("unavailable")), "The Legion service is not running and cannot start at login here", "Start it in a terminal with the installed command"),
        (Service(reading("unknown")), "The Legion service does not answer", "Try again with `legion status --test`"),
        (Service(reading("running", post=False), refuses=True), "The service reports that Post is unavailable", "Run `legion status` to see why"),
        (Service(reading("running"), refuses=True), "The service could not write and read a test letter", "Try again with `legion status --test`"),
        (Service(reading("running"), fails=httpx.ReadTimeout("slow")), "It did not answer in time", "Try again with `legion status --test`"),
        (
            Service(reading("running", running=version("legion")), fails=PostError("Post is unavailable", code="missing")),
            "The running Legion service must be restarted for this test",
            "Run `legion service register`",
        ),
        (
            Service(reading("running", running="0.1.0"), fails=PostError("Post is unavailable", code="missing")),
            f"Legion {version('legion')} is installed, but the service is still running 0.1.0",
            "Run `legion service register`",
        ),
    ],
    ids=["stopped", "no-login-start", "silent", "unavailable", "refused", "timeout", "no-route", "older"],
)
def test_the_post_proof_names_the_step_that_helps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: Service, problem: str, fix: str) -> None:
    assert post_proof(monkeypatch, service, tmp_path) == Proof(name="Post", works=False, problem=problem, fix=fix)
    assert service.sent <= 1


def test_a_service_without_the_route_answers_as_missing() -> None:
    client = PostClient(httpx.Client(), Path.home())
    with pytest.raises(PostError) as refused:
        client.checked_response(httpx.Response(404, json={"detail": "Not Found"}))
    assert refused.value.code == "missing"


def test_a_missing_python_is_said_so(monkeypatch: pytest.MonkeyPatch) -> None:
    error = "error: No interpreter found for Python >=3.12 in search path"
    monkeypatch.setattr(_proofs, "run_command", lambda *_args, **_options: RunResult(exit_code=2, output="", error=error, timed_out=False))
    assert _proofs.hook_proof("legion") == Proof(name="Start hook", works=False, problem="uv found no Python 3.12 or newer", fix="Install Python 3.12 or newer")


def test_a_missing_uv_gives_the_install_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda *_args, **_options: None)
    proof = _proofs.hook_proof("legion")
    assert (proof.works, proof.problem) == (False, "uv was not found")
    assert proof.fix is not None
    assert proof.fix + "." == bootstrap_recovery(updating=False)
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


def test_no_installed_command_in_uvs_folder_is_said_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_proofs, "bin_directory", lambda _uv: tmp_path)
    proof = _proofs.tools_proof("legion")
    assert (proof.works, proof.problem) == (False, "No installed Legion command was found in uv's tool folder, so its tools were not tested")
    assert proof.fix is not None
    assert proof.fix + "." == bootstrap_recovery(updating=False)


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
