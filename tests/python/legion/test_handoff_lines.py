# The lines that a saved handoff shows on the dashboard.
import re
import time
from pathlib import Path

import pytest
from legion.services.sessions._session_handoff import HandoffLine, needs_you_lines

HANDOFF = """## Now
Waiting for the hosted tests of pull request 615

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


@pytest.mark.parametrize("answers", [("A" * 40,), ("Done", "Not now"), ("First", "Second", "Third", "Fourth")])
def test_a_final_answers_line_keeps_the_order_and_leaves_the_details(answers: tuple[str, ...]) -> None:
    choices = " | ".join(answers)
    (line,) = needs_you_lines(f"## Needs you\n- Merge it\n  Tests are green.\n  Answers: {choices}\n\n")
    assert line.details == "Tests are green."
    assert line.answers == answers


@pytest.mark.parametrize("choices", ["A | B | C | D | E", "A" * 41, "Done |  | Not now", "Done | Done", "`Done | Not now`"])
def test_invalid_answers_stay_in_the_details(choices: str) -> None:
    (line,) = needs_you_lines(f"## Needs you\n- Merge it\n  Tests are green.\n  Answers: {choices}\n")
    assert line == HandoffLine("Merge it", f"Tests are green.\nAnswers: {choices}", unused_answers=1)


@pytest.mark.parametrize(
    ("choice", "shown"),
    [
        ("Use https://example.com/page?mode=read", "Use [link removed]"),
        ("\u200c" * 40, r"\u200c" * 40),
        ("می\u200cروم", r"می\u200cروم"),
    ],
)
def test_choices_changed_by_display_cleaning_stay_in_the_details(choice: str, shown: str) -> None:
    (line,) = needs_you_lines(f"## Needs you\n- Pick a choice\n  Answers: Okay | {choice}\n")
    assert line == HandoffLine("Pick a choice", f"Answers: Okay | {shown}", unused_answers=1)


@pytest.mark.parametrize("details", ["Answers: Done | Not now\nTests are green.", "```text\nAnswers: Done | Not now", "`Answers: Done | Not now`"])
def test_answers_come_only_from_a_final_line_outside_a_code_fence(details: str) -> None:
    indented = "\n".join(f"  {line}" for line in details.splitlines())
    (line,) = needs_you_lines(f"## Needs you\n- Merge it\n{indented}\n")
    assert line == HandoffLine("Merge it", details, unused_answers=1)


def test_an_inline_answers_line_is_counted_even_when_the_last_line_gives_buttons() -> None:
    (line,) = needs_you_lines("## Needs you\n- Merge it. Answers: Done | Not now\n  Answers: Done | Not now\n")
    assert line.answers == ("Done", "Not now")
    assert line.unused_answers == 1


@pytest.mark.parametrize("body", ["none", "- none", "- None.", "Nothing for now.", "```\n- fenced\n```", "- "])
def test_text_without_a_bullet_makes_no_line(body: str) -> None:
    assert needs_you_lines(f"## Now\nnone\n## Needs you\n{body}\n") == []


@pytest.mark.parametrize(
    "word",
    [
        "https://user:secret@example.com/a",
        "https://user@example.com/a",
        "https://example.com/a?token=secret",
        "ftp://example.com/secret",
        "file:///secret",
        "https://example.com\\@secret.example",
        "https://[secret",
        "https://ex%D0%B0mple.org/secret",
        "https://ex\u0430mple.org/secret",
        "https://\uff45xample.org/secret",
        "_https://example.com/a?sig=secret",
        "1https://example.com/a?sig=secret",
        "**https://example.com/secret**",
        # A rejected part must not leave two halves that join into a new link.
        "other:<ftp://example.org>//secret.example",
        "https:<https://example.org>//secret.example?q=1",
    ],
)
def test_a_word_that_fails_the_link_check_is_removed_whole(word: str) -> None:
    text = f"## Now\n## Needs you\n- Merge it {word}\n  See {word} then answer.\n"
    (line,) = needs_you_lines(text)
    assert line == HandoffLine("Merge it [link removed]", "See [link removed] then answer.")


@pytest.mark.parametrize(
    ("bullet", "text", "link"),
    [
        ("Merge it https://example.com/pull/1.", "Merge it", "https://example.com/pull/1"),
        ("Merge it (https://example.com/pull/1).", "Merge it", "https://example.com/pull/1"),
        ("Merge it (see https://example.com/pull/1)", "Merge it (see https://example.com/pull/1)", "https://example.com/pull/1"),
        ("Merge it <https://example.org/a!>.", "Merge it", "https://example.org/a!"),
        ("Merge [pull request 1](http://example.com/wiki/A_(b))", "Merge pull request 1", "http://example.com/wiki/A_(b)"),
        ("Read <https://example.com/a> and answer", "Read <https://example.com/a> and answer", None),
        ("Run <javascript:alert(1)>", "Run <javascript:alert(1)>", None),
        ("Open https:/example.org/?q=1", "Open https:/example.org/?q=1", None),
        ("https://example.com/pull/1", "https://example.com/pull/1", "https://example.com/pull/1"),
        ("Merge https://xn--exmple-4nf.org/pull/1", "Merge", "https://xn--exmple-4nf.org/pull/1"),
        ("Merge http://[::1]:8080/pull/1", "Merge", "http://[::1]:8080/pull/1"),
        ("Read https://one.example/[go](https://two.example)", "Read", "https://one.example/[go](https://two.example)"),
        ("[https://one.example](https://two.example)", "https://two.example", "https://two.example"),
    ],
)
def test_the_checked_link_at_the_end_of_a_bullet_opens(bullet: str, text: str, link: str | None) -> None:
    assert needs_you_lines(f"## Now\n## Needs you\n- {bullet}\n") == [HandoffLine(text, "", link)]


@pytest.mark.parametrize("word", ["x" * 200_000, "x" * 200_000 + " https://example.com/a", "[](x" * 50_000, "https://" + "\u044f" * 100_000, "https://example.com/" + ")" * 200_000])
def test_a_long_word_is_read_at_once(word: str) -> None:
    started = time.perf_counter()
    needs_you_lines(f"## Now\n## Needs you\n- {word}\n  {word}\n")
    # A generous bound: the quadratic search took minutes on these.
    assert time.perf_counter() - started < 5


def test_a_heading_with_many_spaces_is_read_at_once() -> None:
    started = time.perf_counter()
    needs_you_lines(f"## Now\n## x{' ' * 200_000}x\n## Needs you\n")
    # A generous bound: the quadratic replacement took minutes on this.
    assert time.perf_counter() - started < 5


def test_only_a_heading_in_the_first_column_starts_or_ends_a_section() -> None:
    evidence = "## Now\n## Recent evidence\n- A list item\n  ## Needs you\n- evidence, not a need\n"
    assert needs_you_lines(evidence) == []
    detail = "## Now\n## Needs you\n- First\n\n  ## Why\n  It costs less.\n- Second\n"
    assert [(line.text, line.details) for line in needs_you_lines(detail)] == [("First", "## Why\nIt costs less."), ("Second", "")]
    controls = "## Now\nNext.\n## Branch\nmain\x0b## Needs you\x0b\n- trailing, not a need\n"
    assert needs_you_lines(controls) == []


def test_markup_stays_text_and_control_characters_show_as_codes() -> None:
    (line,) = needs_you_lines("## Now\n## Needs you\n- <b>[red]</b> \x1b[31m\u202eevil\n\t\x07bell\n")
    assert line == HandoffLine("<b>[red]</b> \\x1b[31m\\u202eevil", "\\x07bell")


def test_the_example_bullet_of_the_overseer_skill_makes_a_line_with_its_link() -> None:
    rule = Path(__file__).parents[3] / "plugins/legion/skills/legion-overseer/references/communication.md"
    (example,) = re.findall(r"```markdown\n(- .+?)\n```", rule.read_text(encoding="utf-8"), re.DOTALL)
    (line,) = needs_you_lines(f"## Now\n## Needs you\n{example}\n")
    assert line.text.startswith("my-project: ")
    assert line.link == "https://example.com/my-project/pull/12"
