# The lines and the activity that a saved handoff shows on the dashboard.
import pytest
from legion.services.sessions._session_handoff import HandoffLine, activity_line, needs_you_lines

HANDOFF = """## Now
Activity: Waiting for the hosted tests of pull request 615

## Needs you
- shop: Merge pull request 612, the card form <https://example.com/shop/pull/612>
  Tests are green.
    - A nested point.

  ```text
  - not a bullet of its own
  ```
- Which of the three hosts do we rent?

A plain paragraph.
```
- fenced
```
## Recent evidence
- not a need
"""


def test_bullets_of_needs_you_become_lines_with_their_details() -> None:
    first, second = needs_you_lines(HANDOFF)
    assert first == HandoffLine(
        "shop: Merge pull request 612, the card form",
        "Tests are green.\n  - A nested point.\n\n```text\n- not a bullet of its own\n```",
        "https://example.com/shop/pull/612",
    )
    assert second == HandoffLine("Which of the three hosts do we rent?")
    assert activity_line(HANDOFF) == "Waiting for the hosted tests of pull request 615"


@pytest.mark.parametrize("body", ["none", "- none", "- None.", "Nothing for now.", "```\n- fenced\n```", "- "])
def test_text_without_a_bullet_makes_no_line(body: str) -> None:
    assert needs_you_lines(f"## Now\nActivity: none\n## Needs you\n{body}\n") == []
    assert activity_line("## Now\nActivity: none.\n") is None
    assert activity_line("## Now\nNext.\n## Branch\nActivity: elsewhere\n") is None


@pytest.mark.parametrize(
    "link",
    [
        "https://user:secret@example.com/a",
        "https://user@example.com/a",
        "https://example.com/a?token=secret",
        "ftp://example.com/secret",
        "file:///secret",
        "https://example.com\\@secret.example",
        "https://[secret",
    ],
)
def test_an_unsafe_link_is_dropped_from_every_line(link: str) -> None:
    text = f"## Now\nActivity: Waiting for <{link}>\n## Needs you\n- Merge it <{link}>\n  See {link}, then answer.\n"
    (line,) = needs_you_lines(text)
    assert (line.link, line.text) == (None, "Merge it")
    assert "secret" not in line.details + (activity_line(text) or "")


@pytest.mark.parametrize(
    ("bullet", "text", "link"),
    [
        ("Merge it https://example.com/pull/1.", "Merge it", "https://example.com/pull/1"),
        ("Merge [pull request 1](http://example.com/wiki/A_(b))", "Merge pull request 1", "http://example.com/wiki/A_(b)"),
        ("Read <https://example.com/a> and answer", "Read <https://example.com/a> and answer", None),
        ("Run <javascript:alert(1)>", "Run <javascript:alert(1)>", None),
        ("https://example.com/pull/1", "https://example.com/pull/1", "https://example.com/pull/1"),
    ],
)
def test_the_link_at_the_end_of_a_bullet_opens(bullet: str, text: str, link: str | None) -> None:
    assert needs_you_lines(f"## Now\n## Needs you\n- {bullet}\n") == [HandoffLine(text, "", link)]


@pytest.mark.parametrize("before", ["_", "1", "(", "**"])
def test_an_unsafe_link_glued_to_other_text_is_dropped_too(before: str) -> None:
    (line,) = needs_you_lines(f"## Now\n## Needs you\n- Merge it\n  {before}https://example.com/a?sig=secret\n")
    assert "secret" not in line.details


def test_bold_marks_are_not_part_of_a_link() -> None:
    (line,) = needs_you_lines("## Now\n## Needs you\n- Merge it **https://example.com/pull/1**\n")
    assert line.link == "https://example.com/pull/1"


def test_markup_stays_text_and_control_characters_show_as_codes() -> None:
    (line,) = needs_you_lines("## Now\n## Needs you\n- <b>[red]</b> \x1b[31m\u202eevil\n\t\x07bell\n")
    assert line == HandoffLine("<b>[red]</b> \\x1b[31m\\u202eevil", "\\x07bell")
