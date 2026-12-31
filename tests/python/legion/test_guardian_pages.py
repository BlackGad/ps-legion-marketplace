import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from cli_runner import run, terminal
from legion.cli import _guardian_page
from legion.cli._guardian_page import GuardianPage
from legion.cli._guardians_page import GuardiansPage
from legion.cli._new_session_page import NewSessionPage
from legion.cli._status_page import StatusPage
from legion.console._danger_box import DangerBox
from legion.reports._guardians import GuardiansReport
from legion.reports._status import StatusReport
from legion.core._launch_record import GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_delete import delete_guardian
from legion.services.guardians._guardian_row import guardian_rows
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore
from legion.services.status._models import ServiceReading, ServiceStatus
from legion.services.stores import Stores
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually

DOWN = "\x1b[B"
UP = "\x1b[A"
ESC = "\x1b"
OPEN_LIST = DOWN + "\r"
REPLACE = "\x01\x0b"


def guardians_page(home: Path) -> GuardiansPage:
    return GuardiansPage(
        GuardianStore(home),
        GuardiansReport(Stores(home), "legion"),
        GuardianPage(Stores(home), color=False),
        NewSessionPage(GuardianStore(home), color=False),
        color=False,
    )


def exercise_page(monkeypatch: pytest.MonkeyPatch, page: Callable[[], object], steps: Callable[[PipeInput, Callable[[], str]], None]) -> str:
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
    eventually(lambda: screen().count("Save the changes?") > questions, "save choices appeared")
    pipe.send_text("\r")


def test_enter_opens_a_guardian_and_renames_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review changes"]), "Character")
    keys = OPEN_LIST + "\r\r" + REPLACE + "River Keeper\r" + ESC * 2 + UP * 2 + "\r"
    with terminal(monkeypatch, keys, rows=30) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River Keeper", ["Review changes"])
    assert "Rename Guardian" in screen.getvalue()


@pytest.mark.parametrize("page", ["status", "guardians"])
@pytest.mark.parametrize("cancel", [False, True])
def test_opening_a_guardian_without_duties_asks_for_the_duty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, page: str, cancel: bool) -> None:
    monkeypatch.setattr("legion.host._host_client.read_service", lambda _home: ServiceReading(service=ServiceStatus(state="unavailable")))
    store = GuardianStore(tmp_path)
    profile = store.guardian_profile("river")
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b"\xef\xbb\xbf# River Keeper\r\n\r\nPlain and short.\r\n")
    notes = store.guardian_notes("river")
    notes.write_bytes(b"Keep this note.\r\n")
    before = {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in (profile, notes)}
    if page == "status":
        view = StatusPage(StatusReport(Stores(tmp_path)), lambda _: pytest.fail("expected a duty question"), color=False).show
        ready = "Add duty"
        returned = "Refresh"
    else:
        view = guardians_page(tmp_path).show
        ready = "Needs repair"
        returned = "New Guardian"

    def repair(pipe: PipeInput, screen: Callable[[], str]) -> None:
        eventually(lambda: ready in screen(), "Guardian repair row", timeout=5)
        pipe.send_text("\r")
        eventually(lambda: "Guardian duty" in screen(), "duty question", timeout=5)
        entered = len(screen())
        pipe.send_text(ESC if cancel else "Review changes\r")
        eventually(lambda: returned in screen()[entered:], "return to the list", timeout=5)
        pipe.send_text(ESC)

    output = exercise_page(monkeypatch, view, repair)
    assert "River Keeper" in output
    assert "Guardian river needs a duty." in output
    assert "Guardian name" not in output
    assert store.read_guardian("river") == (None if cancel else Guardian("river", "River Keeper", ["Review changes"]))
    assert {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in before} == before


def test_guardian_list_creates_and_renames_without_a_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keys = "\rRiver\rReview changes\rCalm and short.\rR" + REPLACE + "River Keeper\r" + ESC
    with terminal(monkeypatch, keys, rows=25) as screen:
        guardians_page(tmp_path).show()
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River Keeper", ["Review changes"])
    output = screen.getvalue()
    for label in ("No Guardians yet.", "New Guardian", "Guardian name", "Guardian duty", "Persona and tone", "Rename Guardian"):
        assert label in output
    assert guardian_rows(Stores(tmp_path))[0].last_activity is None


def test_guardian_shows_previews_and_saves_character_and_notes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "# River\n\n## Persona and tone\nCalm\nShort\nPlain\nHidden character")
    notes = profile.with_name("notes.md")
    notes.write_text("First note\nSecond note\nThird note\nHidden note", encoding="utf-8")
    with terminal(monkeypatch, ESC, rows=25) as screen:
        GuardianPage(Stores(tmp_path), color=False).show("river")
    output = screen.getvalue()
    assert output.index("Guardian ─") < output.index("Duties ─") < output.index("Actions ─") < output.index("Back")
    assert output.count("+1 more line") == 2
    assert "Calm" in output
    assert "Persona and tone" not in output
    assert "Hidden character" not in output
    assert "Hidden note" not in output

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "River · Character" in screen(), "character editor opened")
        visits = screen().count("❯ Character")
        pipe.send_text("\rClear")
        finish(pipe, screen)
        eventually(lambda: screen().count("❯ Character") > visits, "returned to the character row")
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "River · Notes" in screen(), "notes editor opened")
        visits = screen().count("❯ Notes")
        pipe.send_text("\rRemember this")
        finish(pipe, screen)
        eventually(lambda: screen().count("❯ Notes") > visits, "returned to the notes row")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert profile.read_text(encoding="utf-8").endswith("\nClear")
    assert notes.read_text(encoding="utf-8").endswith("\nRemember this")


def test_guardian_adds_edits_and_deletes_duties(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 3 + "\r")
        eventually(lambda: "River · Duty" in screen(), "duty editor opened")
        visits = screen().count("❯ • Review")
        pipe.send_text(ESC)
        eventually(lambda: screen().count("❯ • Review") > visits, "returned to the duty")
        editors = screen().count("River · Duty")
        pipe.send_text(DOWN + "\r")
        eventually(lambda: screen().count("River · Duty") > editors, "new duty editor opened")
        pipe.send_text("Write\rnotes")
        finish(pipe, screen)
        eventually(lambda: "❯ • Write notes" in screen(), "pointer is on the new duty")
        editors = screen().count("River · Duty")
        pipe.send_text("R")
        eventually(lambda: screen().count("River · Duty") > editors, "duty editor reopened")
        pipe.send_text("!")
        finish(pipe, screen)
        eventually(lambda: "❯ • Write notes!" in screen(), "new text appeared on the duty row")
        pipe.send_text("x")
        eventually(lambda: "Delete this duty?" in screen(), "duty confirmation opened")
        rows = screen().count("❯ • Write notes!")
        pipe.send_text("no\r")
        eventually(lambda: screen().count("❯ • Write notes!") > rows, "declining kept the duty selected")
        confirmations = screen().count("Delete this duty?")
        pipe.send_text("X")
        eventually(lambda: screen().count("Delete this duty?") > confirmations, "duty confirmation reopened")
        remaining = screen().count("❯ • Review")
        pipe.send_text("yes\r")
        eventually(lambda: screen().count("❯ • Review") > remaining, "pointer returned to the remaining duty")
        pipe.send_text(ESC)

    output = exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert "Write notes!" in output
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Review"])


def test_the_only_duty_is_explained_when_the_owner_tries_to_delete_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        eventually(lambda: "Add a duty" in screen(), "the page opened")
        assert "A Guardian needs at least one duty." not in screen()
        pipe.send_text(DOWN * 3 + "x")
        eventually(lambda: "A Guardian needs at least one duty." in screen(), "the reason appeared")
        pipe.send_text(ESC)

    output = exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert "Delete this duty?" not in output
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Review"])


def test_duty_with_121_characters_keeps_the_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 4 + "\r")
        eventually(lambda: "River · Duty" in screen(), "duty editor opened")
        pipe.send_text("a" * 121)
        finish(pipe, screen)
        eventually(lambda: "Shorten the text to 120 characters" in screen(), "duty length error")
        assert "121 of 120" in screen()
        assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Review"])
        pipe.send_text("\x7f")
        finish(pipe, screen)
        eventually(lambda: "❯ • aaaa" in screen(), "duty row appeared")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Review", "a" * 120])


@pytest.mark.parametrize("field", ["Character", "Duty"])
def test_changed_guardian_keeps_the_draft_and_asks_again(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, field: str) -> None:
    guardian = Guardian("river", "River", ["Original", "Other duty"])
    profile = GuardianStore(tmp_path).create_guardian(guardian, "Original")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * (1 if field == "Character" else 3) + "\r")
        eventually(lambda: f"River · {field}" in screen(), "field editor opened")
        if field == "Character":
            profile.write_text("Newer", encoding="utf-8")
        else:
            GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, name="Newer name", duties=["Newer", "Other duty"]))
        pipe.send_text(" draft")
        finish(pipe, screen)
        eventually(lambda: "Save will replace the newer text." in screen(), "concurrent edit notice")
        assert "Discard" in screen()
        assert "Continue editing" in screen()
        assert profile.read_text(encoding="utf-8") == ("Newer" if field == "Character" else "Original")
        assert GuardianStore(tmp_path).read_guardian("river") == (guardian if field == "Character" else Guardian("river", "Newer name", ["Newer", "Other duty"]))
        selected = "❯ Character" if field == "Character" else "❯ • Original"
        visits = screen().count(selected)
        pipe.send_text("\r")
        eventually(lambda: screen().count(selected) > visits, "returned to the changed row")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    if field == "Character":
        assert profile.read_text(encoding="utf-8") == "Original draft"
    else:
        assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Newer name", ["Original draft", "Other duty"])


def test_guardian_list_confirms_deletion_with_a_session_in_use(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")
    GuardianStore(tmp_path).create_guardian(Guardian("stone", "Stone", ["Write"]), "Direct")
    session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    publish_launch(
        tmp_path,
        GuardianLaunch(
            session.conversations[0].tool,
            session.conversations[0].account,
            "a" * 32,
            guardian=session.guardian,
            repo=tmp_path,
            session_id=session.id,
            conversation_id=session.conversations[0].id,
        ),
    )
    page = guardians_page(tmp_path)
    with terminal(monkeypatch, "xno\r" + ESC, rows=25) as declined:
        page.show()
    assert profile.exists()
    assert not SessionStore(tmp_path).session_removed(session.id)
    assert "Delete this Guardian?" in declined.getvalue()
    with terminal(monkeypatch, "Xyes\r\r" + ESC * 2, rows=25) as confirmed:
        page.show()
    assert "This cannot be undone." in confirmed.getvalue()
    assert "Stone ─" in confirmed.getvalue()
    assert not profile.exists()
    assert SessionStore(tmp_path).session_removed(session.id)


def test_the_delete_question_counts_the_packs_and_stops_at_new_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")
    session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    docs = profile.parent / "docs"
    shown = docs / "20260314-174455-ab12"
    shown.mkdir(parents=True)
    (shown / "Notes.txt").touch()
    late = docs / "20260314-174456-ab12"
    messages = []

    def confirm(box: DangerBox, *, color: bool) -> bool:
        assert not color
        messages.append(box)
        late.mkdir()
        (late / "index.json").write_text('{"title":"Notes"}', encoding="utf-8")
        return True

    monkeypatch.setattr(_guardian_page, "confirm_danger", confirm)
    with pytest.raises(ValueError, match=rf"^New artifacts since the question: {late.name}\. Start again to review them\.$"):
        GuardianPage(Stores(tmp_path), color=False).delete("river", "River")
    assert messages[0].last_line == "Its 1 artifact is deleted too. This cannot be undone."
    assert profile.is_file()
    assert shown.is_dir()
    assert late.is_dir()
    assert not SessionStore(tmp_path).session_removed(session.id)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows blocks deletion of open files")
def test_guardian_stays_listed_when_a_session_handoff_is_open(tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")
    session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    text = "## Now\nKeep this handoff."
    SessionStore(tmp_path).save_handoff(session.id, text, tags=SessionStore(tmp_path).read_handoff(session.id).tags)
    handoff = SessionStore(tmp_path).sessions_folder() / session.id / "handoff.md"

    with handoff.open(encoding="utf-8") as stream:
        stores = Stores(tmp_path)
        with pytest.raises(OSError, match=r"^Close handoff\.md and try deleting again\.$"):
            delete_guardian(stores, "river")
        assert [row.id for row in guardian_rows(Stores(tmp_path))] == ["river"]
        assert not SessionStore(tmp_path).session_removed(session.id)
        assert stream.read() == text

    stores = Stores(tmp_path)
    assert delete_guardian(stores, "river") == "deleted: Guardian river"
    assert guardian_rows(Stores(tmp_path)) == []
    assert SessionStore(tmp_path).session_removed(session.id)


def test_damaged_guardian_can_open_and_be_deleted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("fern", "Fern", ["Review"]), "Calm")
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")
    profile.unlink()
    GuardianStore(tmp_path).create_guardian(Guardian("stone", "Stone", ["Review"]), "Calm")
    keys = DOWN + "\r" + UP * 2 + "\ryes\r\r" + ESC * 2
    with terminal(monkeypatch, keys, rows=25) as screen:
        guardians_page(tmp_path).show()
    output = screen.getvalue()
    assert "river/profile.md is missing" in output
    assert output.index("river/profile.md is missing") < output.index("Use a readable Guardian folder")
    assert "Delete this Guardian?" in output
    assert "Stone ─" in output
    assert [row.id for row in guardian_rows(Stores(tmp_path))] == ["fern", "stone"]


def test_save_adds_draft_when_the_original_duty_disappeared(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Alpha", "Bravo"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 3 + "\r")
        eventually(lambda: "River · Duty" in screen(), "duty editor opened")
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=["Bravo", "Charlie"]))
        pipe.send_text(" draft")
        finish(pipe, screen)
        eventually(lambda: "Save will add it to the current duties." in screen(), "append confirmation")
        assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Bravo", "Charlie"])
        pipe.send_text("\r")
        eventually(lambda: "❯ • Alpha draft" in screen(), "pointer moved to the appended duty")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Bravo", "Charlie", "Alpha draft"])


def test_rename_and_delete_duty_keep_unrelated_changes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text("\r")
        eventually(lambda: "Rename Guardian" in screen(), "name prompt opened")
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=["Review", "Write"]))
        pipe.send_text(REPLACE + "Harbor\r")
        eventually(lambda: "Harbor ─" in screen(), "new name appeared")
        assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Review", "Write"])

        pipe.send_text(DOWN * 3 + "x")
        eventually(lambda: "Delete this duty?" in screen(), "duty confirmation opened")
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, name="Stone"))
        pipe.send_text("yes\r")
        eventually(lambda: "❯ • Write" in screen(), "pointer moved to remaining duty")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Stone", ["Write"])


def test_deleting_a_changed_duty_keeps_it_and_says_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review", "Write"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN * 3 + "x")
        eventually(lambda: "Delete this duty?" in screen(), "duty confirmation opened")
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=["Test", "Write"]))
        pipe.send_text("yes\r")
        eventually(lambda: "This duty was changed or deleted meanwhile." in screen(), "message appeared")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "River", ["Test", "Write"])


@pytest.mark.parametrize("field", ["Character", "Duty"])
def test_editor_opens_current_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, field: str) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Original"]), "Original")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        eventually(lambda: "❯ Name" in screen(), "Guardian page opened")
        if field == "Character":
            profile.write_text("Fresh", encoding="utf-8")
        else:
            GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=["Fresh"]))
        pipe.send_text(DOWN * (1 if field == "Character" else 3) + "\r")
        eventually(lambda: f"River · {field}" in screen(), "field editor opened")
        if field == "Duty":
            GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, name="Harbor"))
        pipe.send_text(" draft")
        finish(pipe, screen)
        row = "❯ Character" if field == "Character" else "❯ • Fresh draft"
        eventually(lambda: row in screen().split("Save the changes?")[-1], "returned to the edited row")
        pipe.send_text(ESC)

    output = exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert "Save will replace" not in output
    if field == "Character":
        assert profile.read_text(encoding="utf-8") == "Fresh draft"
    else:
        assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Fresh draft"])


def test_deleted_guardian_keeps_the_text_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Calm")

    def edit(pipe: PipeInput, screen: Callable[[], str]) -> None:
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "River · Character" in screen(), "character editor opened")
        stores = Stores(tmp_path)
        delete_guardian(stores, "river")
        pipe.send_text(" draft")
        finish(pipe, screen)
        eventually(lambda: "river/profile.md is missing." in screen(), "save error appeared")
        assert "Calm draft" in screen()
        assert "Continue editing" in screen()
        assert list(profile.parent.iterdir()) == []
        pipe.send_text(DOWN + "\r")
        eventually(lambda: "Delete this Guardian" in screen().split("river/profile.md is missing.")[-1], "returned to Guardian page")
        pipe.send_text(ESC)

    exercise_page(monkeypatch, lambda: GuardianPage(Stores(tmp_path), color=False).show("river"), edit)
    assert list(profile.parent.iterdir()) == []
