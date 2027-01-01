# What waits for the owner: the requests in saved handoffs, in every form of the dashboard.
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import cast

import pytest
from cli_runner import run, terminal
from dashboard_home import DashboardHome, answer
from legion.cli._dashboard_page import DashboardPage
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._widget_book import WidgetBook
from legion.core._home import repo_key
from legion.core._text import text_tag
from legion.reports._dashboard import DashboardGroup
from legion.reports._dashboard_view import dashboard_book
from legion.services.dashboard._reader import DashboardReader
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from test_dashboard import (
    browser_read,
    drawn,
    drawn_view,
    read,
    report,
)
from vt_screen import shown
from waiting import eventually

LINK = "https://example.com/shop/pull/612"
CARD = f"- shop: Merge pull request 612, the card form <{LINK}>"


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DashboardHome:
    monkeypatch.setenv("PATH", str(tmp_path))
    return DashboardHome(tmp_path)


def book(place: DashboardHome, project_id: str = "") -> WidgetBook:
    return DashboardPage(report(place), color=True).read(project_id)


def boxes(place: DashboardHome, entry: str, project_id: str = "") -> dict[str, Box]:
    found = {}
    for piece in book(place, project_id).view(entry).pieces:
        if isinstance(piece, BoxGrid):
            for column in piece.columns:
                found.update({box.id: box for box in column})
    return found


def rows(box: Box) -> list[str]:
    return [row.label.text for row in box.rows]


def test_needs_you_frames_only_current_requests(place: DashboardHome) -> None:
    place.guardian("River")
    session = place.chat("river", "Payment")
    empty = drawn_view(book(place).view("guardian:river"))
    assert "Nothing needs you" in empty
    assert "╭─ Needs you" not in empty
    place.handoff(session.id, "- Approve payment")
    assert "╭─ Needs you" in drawn_view(book(place).view("guardian:river"))


def test_an_answered_question_names_its_project(place: DashboardHome) -> None:
    place.guardian("River")
    session = place.chat("river", "Releases")
    for name in ("shop", "blog"):
        place.project(name)
        place.run(f"{name}-run", "river", place.root / name, "Work")
    place.handoff(session.id, "- shop: Merge the release\n  Answers: Done\n- blog: Merge the release\n  Answers: Done")
    needs = read(place).needs
    assert [need.text for need in needs] == ["Merge the release", "Merge the release"]
    reader = DashboardReader(place.stores, place.inbox)
    questions = [reader.question(need.id) for need in needs]
    assert [question.text for question in questions if question] == ["shop: Merge the release", "blog: Merge the release"]


def test_navigation_keeps_unknown_counts(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.run("payment", "river", shop, "Payment")
    damaged = read(place).model_copy(update={"known": False})
    entry = next(entry for entry in dashboard_book(damaged).entries if entry.id == "guardian:river")
    assert entry.badge.text == "?"


def shop_with_two_sessions(place: DashboardHome) -> Path:
    place.guardian("River")
    place.guardian("Fern")
    shop = place.project("shop", "Open the spring shop", "Payment")
    merge = place.chat("river", "Payment page", shop, minutes=90)
    place.handoff(merge.id, CARD, "  Tests are green.", days=1)
    hosts = place.launch("river", "Hosts", shop, minutes=4)
    place.handoff(hosts.session_id, "- Which of the three hosts do we rent?")
    place.letter(shop, "Which card brands do we accept?")
    return shop


def test_only_guardian_requests_wait_for_the_owner_newest_first(place: DashboardHome) -> None:
    shop = shop_with_two_sessions(place)

    data = read(place)
    hosts, merge = data.needs
    assert (hosts.text, hosts.project, hosts.chat_closed, hosts.older) == ("Which of the three hosts do we rent?", repo_key(shop), False, False)
    assert (merge.text, merge.project, merge.guardian, merge.chat_closed, merge.link) == ("Merge pull request 612, the card form", repo_key(shop), "river", True, LINK)
    assert merge.details == "Tests are green."
    assert [(chat.title, chat.window) for chat in data.guardians[0].conversations] == [("Hosts", True)]

    everything = boxes(place, "all")
    assert rows(everything["needs-you"]) == ["Which of the three hosts do we rent?", "Merge pull request 612, the card form"]
    assert everything["needs-you"].badge.text == "2"
    assert rows(everything["inbox"]) == ["Letter in shop"]
    assert everything["inbox"].badge.text == "1"
    assert "open chats" not in everything
    page = boxes(place, f"project:{repo_key(shop)}", repo_key(shop))
    assert rows(page["needs-you"]) == ["Which of the three hosts do we rent?", "Merge pull request 612, the card form"]
    assert rows(page["inbox"]) == ["Letter in shop"]
    assert [row.label.text for row in page["now"].rows] == ["River · Hosts"]
    guardian = boxes(place, "guardian:river")
    assert rows(guardian["needs-you"]) == ["Which of the three hosts do we rent?", "Merge pull request 612, the card form"]
    text = drawn_view(book(place).view(f"project:{repo_key(shop)}"))
    assert "2 need you" in text
    assert LINK not in text


@pytest.mark.parametrize(("days", "older"), [(6.9, False), (7.1, True)])
def test_a_line_that_nobody_confirmed_for_7_days_leaves_the_count(place: DashboardHome, days: float, older: bool) -> None:
    place.guardian("River")
    session = place.chat("river", "Payment page", minutes=14 * 24 * 60)
    place.handoff(session.id, CARD, days=days)

    assert [need.older for need in read(place).needs] == [older]
    box = boxes(place, "all").get("needs-you")
    assert box is not None
    assert box.badge.text == ("" if older else "1")
    assert (box.footer.label.text if box.footer else "") == ("1 older line" if older else "")
    if older:
        assert box.footer
        assert box.footer.detail
        assert LINK in drawn_view(box.footer.detail)


def test_a_chat_without_a_window_is_quiet(place: DashboardHome) -> None:
    place.guardian("River")
    shop = place.project("shop")
    place.chat("river", "Untitled work", shop)

    text = drawn(report(place))
    assert "Untitled work" not in text
    assert "Quiet  shop · River" in text
    assert "No open window." in drawn_view(book(place).view("guardian:river"))
    assert not read(place).projects[0].under_work


@pytest.mark.parametrize(
    ("folders", "minutes", "fallback"),
    [
        pytest.param((), 0, None, id="no-project"),
        pytest.param(("shop",), 0, "shop", id="one-project"),
        pytest.param(("shop", "blog"), 0, None, id="two-projects"),
        pytest.param(("shop",), 90, None, id="closed-chat"),
    ],
)
def test_only_a_unique_project_name_is_removed_from_the_text(place: DashboardHome, folders: tuple[str, ...], minutes: int, fallback: str | None) -> None:
    place.guardian("River")
    projects = {name: place.project(name) for name in ("shop", "blog")}
    keys = {name: repo_key(path) for name, path in projects.items()}
    place.chat("river", "Other work", projects["blog"])
    session = place.chat("river", "Payment page", *(projects[name] for name in folders), minutes=minutes)
    place.handoff(session.id, "- Release: Publish it", "- Blog: Merge it", "- shop:nothing")

    fallback_key = keys[fallback] if fallback else None
    expected = [("Release: Publish it", fallback_key), ("Merge it", keys["blog"]), ("shop:nothing", fallback_key)]
    assert [(need.text, need.project) for need in read(place).needs] == expected
    for entry in ("all", "guardian:river"):
        assert rows(boxes(place, entry)["needs-you"]) == [text for text, _ in expected]
    for key in keys.values():
        page = boxes(place, f"project:{key}", key)
        expected_rows = [text for text, project in expected if project == key]
        assert (rows(page["needs-you"]) if "needs-you" in page else []) == expected_rows


@pytest.mark.parametrize("east_first", [True, False])
def test_an_ambiguous_project_name_stays_in_the_text(place: DashboardHome, east_first: bool) -> None:
    place.guardian("River")
    east = place.project("east/work/demo")
    west = place.project("west/work/demo")
    session = place.chat("river", "Cards", east)
    place.run("demo-1", "river", east if east_first else west, "Other work")
    text = "work/demo: Merge cards"
    place.handoff(session.id, f"- {text}")

    data = read(place)
    assert [project.name for project in data.projects] == ["work/demo", "work/demo"]
    assert [project.path for project in data.projects] == ([east, west] if east_first else [west, east])
    (need,) = data.needs
    assert (need.text, need.project, need.guardian) == (text, repo_key(east), "river")
    for entry in ("all", "guardian:river"):
        assert rows(boxes(place, entry)["needs-you"]) == [text]
    key = repo_key(east)
    assert rows(boxes(place, f"project:{key}", key)["needs-you"]) == [text]
    key = repo_key(west)
    assert "Nothing needs you" in drawn_view(book(place, key).view(f"project:{key}"))


@pytest.mark.parametrize("damage", ["binary", "cut", "long now", "folder"])
def test_one_bad_handoff_leaves_the_others_on_the_dashboard(place: DashboardHome, damage: str) -> None:
    place.guardian("River")
    good = place.chat("river", "Good")
    bad = place.chat("river", "Bad")
    place.handoff(good.id, "- Merge it")
    path = place.handoff(bad.id, "- Still read")
    if damage == "binary":
        path.write_bytes(b"## Now\n## Needs you\n- Half \xff\n")
    elif damage == "cut":
        # The size limit cuts the link of this line in the middle.
        head = "## Now\n## Needs you\n- Merge https://example.com/pull/"
        path.write_text(head.replace("- Merge", "x" * (1024 * 1024 - len(head) - 1) + "\n- Merge") + "612345\n", encoding="utf-8", newline="\n")
    elif damage == "long now":
        path.write_text("## Now\n" + "x" * 2000 + "\n## Needs you\n- Still read\n", encoding="utf-8")
    else:
        path.unlink()
        path.mkdir()

    data = read(place)

    assert sorted(need.text for need in data.needs) == (["Merge it", "Still read"] if damage == "long now" else ["Merge it"])
    assert [bad.id in problem.message for problem in data.problems if damage != "folder"] == ([] if damage in ("long now", "folder") else [True])
    assert bool(data.problems) == (damage != "long now")
    assert data.known


def test_each_bullet_is_its_own_row_and_a_new_link_closes_the_open_one(place: DashboardHome) -> None:
    place.guardian("River")
    session = place.chat("river", "Payment page")
    one, two, three = (f"- Merge <https://example.com/pull/{number}>" for number in (1, 2, 3))
    place.handoff(session.id, one, two, two)

    before = read(place).needs
    assert [need.link for need in before] == [f"https://example.com/pull/{number}" for number in (1, 2, 2)]
    assert len({need.id for need in before}) == 3
    place.handoff(session.id, three, two, two)
    after = read(place).needs
    assert [need.id for need in after[1:]] == [need.id for need in before[1:]]
    assert after[0].id != before[0].id


@pytest.mark.parametrize("by", ["project", "guardian"])
def test_the_terminal_and_the_browser_call_the_same_names_quiet(place: DashboardHome, by: DashboardGroup) -> None:
    place.guardian("River")
    place.project("shop")

    reading = browser_read(place)

    assert sorted(reading["display"]["quiet"]) == sorted(["guardian:river", f"project:{reading['data']['projects'][0]['id']}"])
    quiet = next(line for line in drawn(report(place, by=by)).splitlines() if "Quiet" in line)
    assert "River" in quiet
    assert "shop" in quiet


def test_prepared_answers_change_only_their_questions_id_and_show_in_details_and_json(place: DashboardHome, capsys: pytest.CaptureFixture[str]) -> None:
    place.guardian("River")
    session = place.chat("river", "Payment")
    handoff = ("- Merge it", "  Tests are green.")
    place.handoff(session.id, *handoff, "- Check the receipt")
    old, plain = read(place).needs
    old_hash = text_tag("Merge it\nTests are green.\nNone\n1")[:12]
    assert old.id == f"{session.id}:{old_hash}"

    place.handoff(session.id, *handoff, "  Answers: Done | Not now", "- Check the receipt")
    prepared, still_plain = read(place).needs
    assert prepared.id != old.id
    assert still_plain.id == plain.id
    box = boxes(place, "all")["needs-you"]
    detail = box.rows[0].detail
    assert detail is not None
    assert "Answers: Done | Not now" in drawn_view(detail).splitlines()
    assert "Answers:" not in drawn_view(book(place).view("all"))

    assert run(["--home", str(place.home), "dashboard", "--json"]) == 0
    first, second = answer(capsys.readouterr().out)["needs"]
    assert first["answers"] == ["Done", "Not now"]
    assert first["details"] == "Tests are green."
    assert second["answers"] == []

    place.handoff(session.id, *handoff, "  Answers: Not now | Done", "- Check the receipt")
    assert read(place).needs[0].id != prepared.id


def test_every_printed_form_lists_the_lines_with_their_links(place: DashboardHome, capsys: pytest.CaptureFixture[str]) -> None:
    shop_with_two_sessions(place)
    command = ["--home", str(place.home), "dashboard"]

    assert run([*command, "--json"]) == 0
    data = answer(capsys.readouterr().out)
    assert [need["link"] for need in data["needs"]] == [None, LINK]
    assert data["guardians"][0]["conversations"][0]["window"]
    for form in (["--text"], ["--html"], ["--text", "--width", "50"]):
        assert run([*command, *form]) == 0
        text = capsys.readouterr().out
        assert LINK in text
        assert "Settled long ago" not in text
        assert "Tests are green." in text


def test_the_drawing_follows_the_width(place: DashboardHome) -> None:
    shop_with_two_sessions(place)
    source = book(place)

    wide = drawn_view(source.view("all"), 104)
    narrow = drawn_view(source.view("all"), 50)

    for text in (wide, narrow):
        assert "River  ›" in text
        assert "shop · Tests are green." in text


def test_the_browser_gets_the_lines_and_their_ages(place: DashboardHome) -> None:
    shop_with_two_sessions(place)

    reading = browser_read(place)

    merge = reading["data"]["needs"][1]
    assert merge["details"] == "Tests are green."
    assert reading["display"]["work"][f"need:{merge['id']}"] == {"age": "yesterday"}


@pytest.mark.parametrize(
    ("bullet", "link", "opens"),
    [
        (CARD, LINK, True),
        (CARD, LINK, False),
        ("- shop: Read https://one.example/[go](https://two.example)", "https://one.example/[go](https://two.example)", True),
        ("- shop: [https://one.example](https://two.example)", "https://two.example", True),
    ],
)
def test_enter_shows_the_question_and_then_opens_its_link(place: DashboardHome, monkeypatch: pytest.MonkeyPatch, bullet: str, link: str, opens: bool) -> None:
    place.guardian("River")
    shop = place.project("shop")
    session = place.chat("river", "Payment page", shop)
    place.handoff(session.id, bullet, "  Tests are green.")
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or opens)
    page = DashboardPage(report(place), color=True)

    with terminal(monkeypatch, None, columns=110, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def see(word: str) -> None:
            eventually(lambda: word in "\n".join(shown(screen.getvalue(), 110, 30)), word, timeout=5)

        def visit() -> None:
            try:
                see("Needs you")
                pipe.send_text("\x1b[C\x1b[C\r")
                see("Last confirmed")
                see("[Enter] Open link")
                assert not opened
                pipe.send_text("\r")
                eventually(lambda: opened == [link], "the link opened", timeout=5)
                if not opens:
                    see("Could not open the link.")
                pipe.send_text("\x1b")
                see("[Enter] Open  ")
            finally:
                pipe.send_text("\x03")

        visiting = driver.submit(visit)
        with suppress(KeyboardInterrupt):
            page.show()
        visiting.result()


@pytest.mark.parametrize("width", [68, 130])
@pytest.mark.parametrize("busy", [False, True])
def test_project_overview_puts_goal_last(place: DashboardHome, width: int, busy: bool) -> None:
    place.guardian("River")
    shop = place.project("shop", "Open the shop", "Payment")
    key = repo_key(shop)
    if busy:
        chat = place.launch("river", "Payment", shop)
        place.handoff(chat.session_id, "- shop: Approve payment")
        place.run("payment", "river", shop, "Build checkout")
    text = drawn_view(book(place, key).view(f"project:{key}"), width)
    first = "Approve payment" if busy else "Nothing needs you"
    assert text.index(first) < text.index("Now") < text.index("Milestone in work") < text.index("Goal")


@pytest.mark.parametrize("amount", [1, 5, 12])
def test_project_now_counts_only_runs_and_compacts_reasons(place: DashboardHome, amount: int) -> None:
    place.guardian("River")
    shop = place.project("shop")
    key = repo_key(shop)
    place.launch("river", "Payment", shop)
    for number in range(amount):
        place.run(f"pay-{number}", "river", shop, f"Checkout {number}", intent="Let customers pay.")
    page = boxes(place, f"project:{key}", key)["now"]
    assert page.badge.text == f"{amount} running"
    text = drawn_view(book(place, key).view(f"project:{key}"), 160)
    assert ("Let customers pay." in text) == (amount < 10)


def test_all_work_groups_running_accounts_by_guardian(place: DashboardHome) -> None:
    place.guardian("River")
    place.guardian("Stone")
    place.guardian("Fern")
    shop = place.project("shop", "Open the shop", "Payment")
    blog = place.project("blog")
    window = place.launch("river", "Payment", shop)
    place.handoff(window.session_id, "- shop: Approve payment")
    place.run("pay-1", "river", shop, "Checkout", account="codex-a")
    place.run("pay-2", "river", shop, "Receipts", account="codex-a")
    place.run("news", "stone", blog, "News", account="codex-a")
    place.run("finished", "stone", blog, "Ready", state="done", account="codex-a")
    for width in (65, 160):
        text = drawn_view(book(place).view("all"), width)
        assert text.index("Approve payment") < text.index("Now") < text.index("Accounts at work")
        assert "to close" not in text
        assert "Quiet  Fern" in text
    overview = browser_read(place)["display"]["overview"]
    projects = {group["name"]: group for group in overview["project"]}
    assert projects["shop"]["now"]["running"] == 2
    assert projects["blog"]["now"]["running"] == 1
    accounts = {group["guardian"]: group for group in overview["accounts"]}
    assert accounts["river"]["workers"][0]["count"] == 2
    assert accounts["stone"]["workers"][0]["count"] == 1
