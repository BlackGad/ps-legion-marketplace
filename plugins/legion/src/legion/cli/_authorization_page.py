import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from os import getenv
from shutil import which

from legion.cli._page_helpers import CHANNEL_REFRESH
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Facts,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.core._run import hidden_creation_flags
from legion.core._text import safe_text
from legion.services.dashboard._tokens import (
    IssuedToken,
    StaleTokenError,
    TokenRight,
    TokenStore,
    TokenStoreError,
    TokenView,
)
from legion.services.sessions._session import activity_text


_TITLE = "Authorization"
_NEW = f"{_TITLE} / New token"
_EXPIRED = "Token expired. Change it and sign in within ten minutes."
_WAITING = "The token waits for its first sign-in."
_SIGNED_IN = "✓ Signed in"
_NAME_HINT = "How you recognise it, for example the device"


@dataclass(frozen=True)
class TokenNotice:
    text: str
    token: TokenView | None = None

    def visible(self, tokens: list[TokenView]) -> bool:
        old = self.token
        return old is None or any((token.id, token.revision, token.state) == (old.id, old.revision, old.state) for token in tokens)


def _time(stamp: float) -> str:
    return activity_text(datetime.fromtimestamp(stamp, UTC), clock=True)


def _clipboard_command() -> list[str]:
    if sys.platform == "win32":
        choices = [("clip",)]
    elif sys.platform == "darwin":
        choices = [("pbcopy",)]
    else:
        choices = [("wl-copy",), ("xclip", "-selection", "clipboard")] if getenv("WAYLAND_DISPLAY") else [("xclip", "-selection", "clipboard"), ("wl-copy",)]
    for program, *args in choices:
        if executable := which(program):
            return [executable, *args]
    return []


def _copy_token(command: list[str], text: str) -> bool:
    try:
        result = subprocess.run(
            command,
            input=text.encode("ascii"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=hidden_creation_flags(),
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _last_used(token: TokenView, *, detail: bool = False) -> Cell:
    if token.last_used is not None:
        return Cell(_time(token.last_used))
    label = "waiting for the first sign-in" if detail and token.state == "waiting" else token.state
    return Cell(label, role="low")


def _rights[T](right: TokenRight, toggle: Callable[[], T], *, describe_read: bool = False) -> ActionGroup[T]:
    label = Cell(parts=[Cell("✓", role="done"), Cell(" read")])
    description = [Cell("See the dashboard. Every token may do this", role="muted")] if describe_read else []
    mark = Cell("✓", role="done") if right == "read and answer" else Cell("–", role="muted")
    answer = Cell(parts=[mark, Cell(" answer")])
    return ActionGroup(
        [Action("read", label, None, description), Action("answer", answer, toggle, [Cell("Answer available later", role="muted")], enter="Switch")],
        "What it may do",
    )


class AuthorizationPage:
    def __init__(self, store: TokenStore, *, color: bool) -> None:
        self.store = store
        self.color = color

    def count(self) -> Cell:
        try:
            count = len(self.store.list())
        except TokenStoreError:
            return Cell()
        return Cell(f"{count} {'token' if count == 1 else 'tokens'}", role="muted")

    def show(self) -> None:
        note: TokenNotice | None = None
        problem = ""
        while True:
            action = self._list(note, problem).choose(first=False, reload=partial(self._list, note), every=CHANNEL_REFRESH, scroll_view=True)
            if action is None:
                return
            problem = ""
            try:
                note = action()
            except StaleTokenError as error:
                note = TokenNotice(str(error))
            except TokenStoreError as error:
                note, problem = None, str(error)

    def _list(self, note: TokenNotice | None, problem: str = "") -> Page[TokenNotice | None]:
        title = Section(_TITLE)
        try:
            tokens = self.store.list()
        except TokenStoreError as error:
            return Page(View([title, Lines(["", Cell(f"  {error}", role="low")])]), color=self.color)
        message = problem or (note.text if note and note.visible(tokens) else "")
        intro = ["", Cell(f"  {message}", role="low")] if message else []
        rows = [
            Action(
                str(token.id),
                Cell(safe_text(token.name)),
                partial(self._detail, token),
                [Cell(token.right), Cell(_time(token.made)), _last_used(token)],
                enter="Open",
            )
            for token in tokens
        ]
        groups = [
            ActionGroup(rows, columns=["Name", "May", "Created", "Last used"], empty="No tokens yet. Only this computer can open the dashboard."),
            ActionGroup([Action("new", Cell("New token"), self._new, enter="Open")], "Actions"),
        ]
        view = View([title, Lines([*intro, "", "  Who may open the dashboard from another device."])])
        return Page(view, groups, color=self.color)

    def _new(self) -> TokenNotice | None:
        name, selected = "", "name"
        right: TokenRight = "read"
        view = View([Section(_NEW)])
        while True:
            groups = [
                ActionGroup(
                    [
                        Action(
                            "name",
                            Cell("Name"),
                            partial(str, "name"),
                            [Cell(safe_text(name) or "required", role=None if name else "low")],
                            enter="Open",
                            detail_rows=[[Cell(), Cell(_NAME_HINT, role="muted")]],
                        )
                    ]
                ),
                _rights(right, partial(str, "answer"), describe_read=True),
                ActionGroup([Action("create", Cell("Create"), partial(str, "create"), enter="Create")], "Actions"),
            ]
            action = Page(view, groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return None
            selected = action() or "name"
            if selected == "answer":
                right = "read and answer" if right == "read" else "read"
            elif selected == "create" and name:
                return self._issued(self.store.create(name, right))
            else:
                edit = View([Section(_NEW), Lines(["", Cell(f"  {_NAME_HINT}", role="muted")])])
                value = Page(edit, color=self.color).read(name, prefill=True, prompt="Name       ", max_length=30)
                if value is not None:
                    name = value.strip()
                selected = "answer" if name else "name"

    def _current(self, token_id: int, revision: str) -> TokenView:
        for token in self.store.list():
            if token.id == token_id and token.revision == revision:
                return token
        raise StaleTokenError()

    def _detail(self, token: TokenView) -> TokenNotice | None:
        name = safe_text(token.name)
        title = f"{_TITLE} / {name}"
        selected = "answer"
        load = partial(self._detail_page, token.id, token.revision, title)
        while True:
            action = load().choose(first=False, selected=selected, reload=load, every=CHANNEL_REFRESH, scroll_view=True)
            choice = action() if action is not None else None
            if choice is None:
                return None
            selected, token = choice
            if selected == "answer":
                right = "read and answer" if token.right == "read" else "read"
                self.store.set_right(token, right)
                continue
            revoke = selected == "revoke"
            box = DangerBox(
                "Revoke this token?" if revoke else "Change the token?",
                {"Name": name, "May": token.right},
                "Access stops now. Pages clear on their next check. This cannot be undone." if revoke else "The old token stops working at once. Sign in again with the new one.",
                "revoke" if revoke else "change the token",
            )
            if confirm_danger(box, color=self.color, title=title):
                if revoke:
                    self.store.revoke(token)
                    return TokenNotice(f"{name} was revoked.")
                return self._issued(self.store.change(token))

    def _detail_page(self, token_id: int, revision: str, title: str) -> Page[tuple[str, TokenView]]:
        try:
            token = self._current(token_id, revision)
        except (StaleTokenError, TokenStoreError) as error:
            return Page(View([Section(title), Lines(["", Cell(f"  {error}", role="low")])]), color=self.color)

        def choice(action: str) -> tuple[str, TokenView]:
            return action, token

        facts = {"Created": _time(token.made), "Last used": _last_used(token, detail=True)}
        view = View([Section(title), Lines([""]), Facts(facts, indent="  ")])
        hint = _EXPIRED if token.state == "expired" else "If you no longer have the token, choose Change the token." if token.state == "waiting" else ""
        if hint:
            view = View([*view.pieces, Lines(["", Cell(f"  {hint}", role="low")])])
        groups = [
            _rights(token.right, partial(choice, "answer")),
            ActionGroup(
                [
                    Action("change", Cell("Change the token"), partial(choice, "change"), [Cell("A new one, the old one stops", role="muted")], enter="Change"),
                    Action("revoke", Cell("Revoke", role="danger"), partial(choice, "revoke"), enter="Revoke"),
                ],
                "Actions",
            ),
        ]
        return Page(view, groups, color=self.color)

    def _issued(self, issued: IssuedToken) -> TokenNotice | None:
        note: TokenNotice | None = None
        problem: TokenStoreError | None = None
        command = _clipboard_command()
        copy_label = "Copy the token"

        def copy() -> None:
            nonlocal copy_label
            copy_label = "Copied" if _copy_token(command, issued.text) else "Could not copy the token"

        def load() -> Page[None] | None:
            nonlocal note, problem
            try:
                token = self._current(issued.id, issued.revision)
            except StaleTokenError as error:
                note = TokenNotice(str(error))
                return None
            except TokenStoreError as error:
                problem = error
                return None
            if token.state == "expired":
                note = TokenNotice(_EXPIRED, token)
                return None
            fields = Facts({"Name": safe_text(token.name), "May": token.right}, indent="  ")
            if token.state == "connected":
                note = None
                return Page(View([Section(_NEW), Lines([""]), fields, Lines(["", Cell(f"  {_SIGNED_IN}", role="done")])]), color=self.color)
            note = TokenNotice(_WAITING, token)
            view = View(
                [
                    Section(_NEW),
                    Lines([""]),
                    fields,
                    Lines(
                        [
                            "  Token",
                            Cell(issued.text, role="owner"),
                            "",
                            "  Paste it on the sign-in page of the dashboard.",
                            "  The token is shown only now. Nobody can read it later.",
                            "  It must be used for the first time within ten minutes.",
                            "",
                            Cell("  Waiting for the first sign-in…", role="low"),
                        ]
                    ),
                ]
            )
            actions = [ActionGroup([Action("copy", Cell(copy_label), copy, enter="Copy", stay=True)], "Actions")] if command else []
            return Page(view, actions, color=self.color)

        if page := load():
            page.choose(first=False, reload=load, every=CHANNEL_REFRESH, scroll_view=True)
        if problem is not None:
            raise problem
        return note
