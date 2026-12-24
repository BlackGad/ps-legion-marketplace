from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import pytest
from cli_runner import run, terminal
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually

from legion.cli._guardian_page import GuardianPage
from legion.cli._guardians_page import GuardiansPage
from legion.cli.reports._guardians import GuardiansReport
from legion.core._guardian import Guardian
from legion.core._guardian_row import guardian_rows
from legion.core._guardian_store import change_guardian, create_guardian, read_guardian
from legion.core._home import settings_path
from legion.core._launch_record import launch_path, publish_launch
from legion.core._session_store import create_session, session_removed

DOWN = "\x1b[B"
UP = "\x1b[A"
ESC = "\x1b"
OPEN_LIST = DOWN + "\r"
REPLACE = "\x01\x0b"


def exercise_page(monkeypatch: pytest.MonkeyPatch, page: Callable[[], bool], steps: Callable[[PipeInput, Callable[[], str]], None]) -> str:
    with terminal(monkeypatch, None, rows=25) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def drive() -> None:
            try:
                steps(pipe, screen.getvalue)
            except BaseException:
                pipe.send_text("\x03\x03")
                raise

        editing = driver.submit(drive)
        try:
            page()
        finally:
            editing.result()
        return screen.getvalue()


def finish(pipe: PipeInput, screen: Callable[[], str]) -> None:
    questions = screen().count("Save the changes?")
    pipe.send_text(ESC)
    eventually(lambda: screen().count("Save the changes?") > questions, "save choices appeared", timeout=5)
    pipe.send_text("\r")


def test_enter_opens_a_guardian_and_renames_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    create_guardian(tmp_path, Guardian("river", "River", ["Review changes"]), "Character")
    keys = OPEN_LIST + "\r\r" + REPLACE + "River Keeper\r" + ESC * 2 + UP * 2 + "\r"
    with terminal(monkeypatch, keys, rows=30) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert read_guardian(tmp_path, "river") == Guardian("river", "River Keeper", ["Review changes"])
    assert "Rename Guardian" in screen.getvalue()


def test_guardian_list_creates_and_renames_without_a_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keys = "\rRiver\rReview changes\rCalm and short.\rR" + REPLACE + "River Keeper\r" + ESC
    with terminal(monkeypatch, keys, rows=25) as screen:
        GuardiansPage(tmp_path, GuardiansReport(tmp_path, "legion"), color=False).show()
    assert read_guardian(tmp_path, "river") == Guardian("river", "River Keeper", ["Review changes"])
    output = screen.getvalue()
    for label in ("No Guardians yet.", "New Guardian", "Guardian name", "Guardian duty", "Persona and tone", "Rename Guardian"):
        assert label in output
    assert guardian_rows(tmp_path)[0].last_activity is None


def test_guardian_shows_previews_and_saves_character_and_notes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Calm\nShort\nPlain\nHidden character")
    notes = profile.with_name("notes.md")
    notes.write_text("First note\nSecond note\nThird note\nHidden note", encoding="utf-8")
    row = guardian_rows(tmp_path)[0]
    with terminal(monkeypatch, ESC, rows=25) as screen:
        GuardianPage(tmp_path, color=False).show(row)
    output = screen.getvalue()
    assert output.index("Guardian ─") < output.index("Duties ─") < output.index("Actions ─") < output.index("Back")
    assert output.count("+1 more line") == 2
    assert "Hidden character" not in output
    assert "Hidden note" not in output

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "River · Character" in screen(), "character editor opened", timeout=5)
        visits = screen().count("❯ Character")
        pipe.send_text("\rClear")
        finish(pipe, screen)
        eventually(lambda: screen().count("❯ Character") > visits, "returned to the character row", timeout=5)
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "River · Notes" in screen(), "notes editor opened", timeout=5)
        visits = screen().count("❯ Notes")
        pipe.send_text("\rRemember this")
        finish(pipe, screen)
        eventually(lambda: screen().count("❯ Notes") > visits, "returned to the notes row", timeout=5)
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(tmp_path, color=False).show(row), edit)
    assert profile.read_text(encoding="utf-8").endswith("\nClear")
    assert notes.read_text(encoding="utf-8").endswith("\nRemember this")


def test_guardian_adds_edits_and_deletes_duties(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 3 + "x" + DOWN + "\r")
        eventually(lambda: "River · Duty" in screen(), "new duty editor opened", timeout=5)
        pipe.send_text("Write\rnotes")
        finish(pipe, screen)
        eventually(lambda: "❯ • Write notes" in screen(), "pointer is on the new duty", timeout=5)
        editors = screen().count("River · Duty")
        pipe.send_text("R")
        eventually(lambda: screen().count("River · Duty") > editors, "duty editor reopened", timeout=5)
        pipe.send_text("!")
        finish(pipe, screen)
        eventually(lambda: "❯ • Write notes!" in screen(), "new text appeared on the duty row", timeout=5)
        pipe.send_text("x")
        eventually(lambda: "Delete this duty?" in screen(), "duty confirmation opened", timeout=5)
        rows = screen().count("❯ • Write notes!")
        pipe.send_text("no\r")
        eventually(lambda: screen().count("❯ • Write notes!") > rows, "declining kept the duty selected", timeout=5)
        confirmations = screen().count("Delete this duty?")
        pipe.send_text("X")
        eventually(lambda: screen().count("Delete this duty?") > confirmations, "duty confirmation reopened", timeout=5)
        pipe.send_text("yes\r")
        eventually(lambda: "❯ • Review" in screen(), "pointer returned to the remaining duty", timeout=5)
        pipe.send_text(ESC)

    output = exercise_page(monkeypatch, lambda: GuardianPage(tmp_path, color=False).show(guardian_rows(tmp_path)[0]), edit)
    assert "A Guardian needs at least one duty." in output
    assert "Write notes!" in output
    assert read_guardian(tmp_path, "river") == Guardian("river", "River", ["Review"])


def test_duty_with_121_characters_keeps_the_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 4 + "\r")
        eventually(lambda: "River · Duty" in screen(), "duty editor opened", timeout=5)
        pipe.send_text("a" * 121)
        finish(pipe, screen)
        eventually(lambda: "Shorten the text to 120 characters" in screen(), "duty length error", timeout=5)
        assert "121 of 120" in screen()
        assert read_guardian(tmp_path, "river") == Guardian("river", "River", ["Review"])
        pipe.send_text("\x7f")
        finish(pipe, screen)
        eventually(lambda: "❯ • aaaa" in screen(), "duty row appeared", timeout=5)
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(tmp_path, color=False).show(guardian_rows(tmp_path)[0]), edit)
    assert read_guardian(tmp_path, "river") == Guardian("river", "River", ["Review", "a" * 120])


@pytest.mark.parametrize("field", ["Character", "Duty"])
def test_changed_guardian_keeps_the_draft_and_asks_again(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, field: str) -> None:
    guardian = Guardian("river", "River", ["Original", "Other duty"])
    profile = create_guardian(tmp_path, guardian, "Original")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * (1 if field == "Character" else 3) + "\r")
        eventually(lambda: f"River · {field}" in screen(), "field editor opened", timeout=5)
        if field == "Character":
            profile.write_text("Newer", encoding="utf-8")
        else:
            change_guardian(tmp_path, guardian, name="Newer name", duties=["Newer", "Other duty"])
        pipe.send_text(" draft")
        finish(pipe, screen)
        eventually(lambda: "Save will replace the newer text." in screen(), "concurrent edit notice", timeout=5)
        assert "Discard" in screen()
        assert "Continue editing" in screen()
        assert profile.read_text(encoding="utf-8") == ("Newer" if field == "Character" else "Original")
        assert read_guardian(tmp_path, "river") == (guardian if field == "Character" else Guardian("river", "Newer name", ["Newer", "Other duty"]))
        selected = "❯ Character" if field == "Character" else "❯ • Original"
        visits = screen().count(selected)
        pipe.send_text("\r")
        eventually(lambda: screen().count(selected) > visits, "returned to the changed row", timeout=5)
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(tmp_path, color=False).show(guardian_rows(tmp_path)[0]), edit)
    if field == "Character":
        assert profile.read_text(encoding="utf-8") == "Original draft"
    else:
        assert read_guardian(tmp_path, "river") == Guardian("river", "Newer name", ["Original draft", "Other duty"])


def test_guardian_list_confirms_deletion_with_links_and_a_session_in_use(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Calm")
    create_guardian(tmp_path, Guardian("stone", "Stone", ["Write"]), "Direct")
    session = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    publish_launch(launch_path(tmp_path, "a" * 32), session.tool, session.account, guardian=session.guardian, repo=tmp_path, channel="", session_id=session.id)
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text('{"schemaVersion":1,"agents":[],"channels":[{"id":"river-bot","kind":"telegram","target":"123","guardian":"river"}]}', encoding="utf-8")
    page = GuardiansPage(tmp_path, GuardiansReport(tmp_path, "legion"), color=False)
    with terminal(monkeypatch, "xno\r" + ESC, rows=25) as declined:
        page.show()
    assert profile.exists()
    assert not session_removed(tmp_path, session.id)
    assert "Will also be deleted" in declined.getvalue()
    assert "river-bot" in declined.getvalue()
    with terminal(monkeypatch, "Xyes\r\r" + ESC * 2, rows=25) as confirmed:
        page.show()
    assert "This cannot be undone." in confirmed.getvalue()
    assert "Stone ─" in confirmed.getvalue()
    assert not profile.exists()
    assert session_removed(tmp_path, session.id)


def test_damaged_guardian_can_open_and_be_deleted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    create_guardian(tmp_path, Guardian("fern", "Fern", ["Review"]), "Calm")
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Calm")
    profile.unlink()
    create_guardian(tmp_path, Guardian("stone", "Stone", ["Review"]), "Calm")
    keys = DOWN + "\r" + UP * 2 + "\ryes\r\r" + ESC * 2
    with terminal(monkeypatch, keys, rows=25) as screen:
        GuardiansPage(tmp_path, GuardiansReport(tmp_path, "legion"), color=False).show()
    output = screen.getvalue()
    assert "river/profile.md is missing" in output
    assert "Delete this Guardian?" in output
    assert "Will also be deleted" not in output
    assert "Stone ─" in output
    assert [row.id for row in guardian_rows(tmp_path)] == ["fern", "stone"]
