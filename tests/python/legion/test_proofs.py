# The proofs that use a function: what they leave behind and what the owner sees.
import json
from pathlib import Path

import pytest
from cli_runner import run
from legion.reports import _proofs
from legion.services.post.letters import InboxRequest, Mailbox, prove_letters
from legion.services.status._models import Proof, ServiceReading, ServiceStatus
from post_fixtures import open_test_post
from test_post import send

PROOFS = [Proof(name="Post", works=True), Proof(name="Start hook", works=False, problem="uv is missing", fix="Run `legion install`")]


def fake_proofs(_home: Path, _command: str) -> list[Proof]:
    return PROOFS


def test_the_post_proof_removes_its_letter_and_leaves_the_others(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        kept = send(post, destination=Mailbox(guardian="keeper"))
        prove_letters(post.letters, post.inbox, tmp_path)
        prove_letters(post.letters, post.inbox, tmp_path)
        assert [row.letter_id for row in post.inbox.list(InboxRequest(action="all")).letters] == [kept]
        assert post.inbox.list(InboxRequest(action="finished")).letters == []


def test_status_shows_one_line_for_each_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    monkeypatch.setattr(_proofs, "run_proofs", fake_proofs)
    assert run(["--home", str(tmp_path), "status", "--test", "--width", "200"]) == 0
    output = capsys.readouterr().out
    assert "Post: works" in output
    assert "Start hook: uv is missing. Run `legion install`." in output
    assert run(["--home", str(tmp_path), "status", "--test", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["proofs"] == [proof.model_dump() for proof in PROOFS]


def test_status_runs_no_proof_unless_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    monkeypatch.setattr(_proofs, "run_proofs", lambda *_: pytest.fail("a proof ran"))
    assert run(["--home", str(tmp_path), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["proofs"] == []
