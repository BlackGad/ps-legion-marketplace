from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from cli_runner import terminal
from legion.cli._inbox_page import InboxPage
from legion.host._post_client import PostClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import Mailbox
from legion.services.post._inbox_models import InboxListing, InboxRow


@pytest.mark.parametrize("width", [40, 80])
def test_inbox_renders_attention_and_escape_does_not_change_a_letter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, width: int) -> None:
    client = Mock(spec=PostClient)
    row = InboxRow(
        letter_id="a" * 32,
        revision=0,
        source=Mailbox(guardian="river"),
        destination=Mailbox(guardian="moss"),
        state="new",
        first_line="Check \x1b]52;terminal behavior",
        saved_at=datetime.now(UTC).timestamp(),
        taken_guardian=None,
        taken_at=None,
        done_at=None,
        note=None,
        reason="moss is deleted",
    )
    client.inbox.return_value = InboxListing(letters=[row], other_count=2)
    page = InboxPage(client, GuardianStore(tmp_path), lambda: None, color=False)

    with terminal(monkeypatch, "\x1b", columns=width, rows=32) as screen:
        page.show()

    output = screen.getvalue()
    assert "moss is deleted" in output
    assert "2 more are waiting or in work" in output
    assert "\x1b]52;terminal" not in output
    assert "\\x1b]52;terminal" in output
    assert client.inbox.call_count == 1
