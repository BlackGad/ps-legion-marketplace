from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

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


def _last_used(token: TokenView, *, detail: bool = False) -> Cell:
    if token.last_used is not None:
        return Cell(activity_text(datetime.fromtimestamp(token.last_used, UTC), clock=True))
    label = "waiting for the first sign-in" if detail and token.state == "waiting" else token.state
    return Cell(label, role="low")


def _rights(right: TokenRight, *, describe_read: bool = False) -> ActionGroup[str]:
    label = Cell(parts=[Cell("✓", role="done"), Cell(" read")])
    description = [Cell("See the dashboard. Every token may do this", role="muted")] if describe_read else []
    mark = Cell("✓", role="done") if right == "read and answer" else Cell("–", role="muted")
    answer = Cell(parts=[mark, Cell(" answer")])
    return ActionGroup(
        [Action("read", label, None, description), Action("answer", answer, partial(str, "answer"), [Cell("Answer available later", role="muted")], enter="Switch")],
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
        note = ""
        while True:
            action = self._list(note).choose(first=False, reload=partial(self._list, note), every=CHANNEL_REFRESH, scroll_view=True)
            if action is None:
                return
            try:
                note = action() or ""
            except (StaleTokenError, TokenStoreError) as error:
                note = str(error)

    def _list(self, note: str) -> Page[str]:
        title = Section(_TITLE)
        try:
            tokens = self.store.list()
        except TokenStoreError as error:
            return Page(View([title], note=str(error)), color=self.color)
        rows = [
            Action(
                str(token.id),
                Cell(safe_text(token.name)),
                partial(self._detail, token),
                [Cell(token.right), Cell(activity_text(datetime.fromtimestamp(token.made, UTC), clock=True)), _last_used(token)],
                enter="Open",
            )
            for token in tokens
        ]
        groups = [
            ActionGroup(rows, columns=["Name", "May", "Created", "Last used"], empty="No tokens yet. Only this computer can open the dashboard."),
            ActionGroup([Action("new", Cell("New token"), self._new, enter="Open")], "Actions"),
        ]
        view = View([title, Lines(["", "  Who may open the dashboard from another device."])], note=note)
        return Page(view, groups, color=self.color)

    def _new(self) -> str:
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
                            detail_rows=[[Cell(), Cell("How you recognise it, for example the device", role="muted")]],
                        )
                    ]
                ),
                _rights(right, describe_read=True),
                ActionGroup([Action("create", Cell("Create"), partial(str, "create"), enter="Create")], "Actions"),
            ]
            action = Page(view, groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return ""
            selected = action() or "name"
            if selected == "answer":
                right = "read and answer" if right == "read" else "read"
            elif selected == "create" and name:
                return self._issued(name, right, self.store.create(name, right))
            else:
                value = Page(view, color=self.color).read(name, prefill=True, prompt="Name       ")
                if value is not None:
                    name = value.strip()
                selected = "answer" if name else "name"

    def _detail(self, token: TokenView) -> str:
        name = safe_text(token.name)
        title = f"{_TITLE} / {name}"
        selected = "answer"
        while True:
            facts = {"Created": activity_text(datetime.fromtimestamp(token.made, UTC), clock=True), "Last used": _last_used(token, detail=True)}
            view = View([Section(title), Lines([""]), Facts(facts, indent="  ")])
            groups = [
                _rights(token.right),
                ActionGroup(
                    [
                        Action("change", Cell("Change the token"), partial(str, "change"), [Cell("A new one, the old one stops", role="muted")], enter="Change"),
                        Action("revoke", Cell("Revoke", role="danger"), partial(str, "revoke"), enter="Revoke"),
                    ],
                    "Actions",
                ),
            ]
            action = Page(view, groups, color=self.color).choose(first=False, selected=selected, scroll_view=True)
            if action is None:
                return ""
            selected = action() or "answer"
            if selected == "answer":
                right = "read and answer" if token.right == "read" else "read"
                self.store.set_right(token, right)
                token = replace(token, right=right)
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
                    return f"{name} was revoked."
                return self._issued(name, token.right, self.store.change(token))

    def _issued(self, name: str, right: TokenRight, issued: IssuedToken) -> str:
        note = _WAITING

        def done() -> bool:
            nonlocal note
            try:
                token = next((token for token in self.store.list() if token.id == issued.id), None)
                if token is None or token.revision != issued.revision or token.right != right:
                    raise StaleTokenError()
                if token.state == "waiting":
                    return False
                note = _SIGNED_IN if token.state == "connected" else _EXPIRED
            except (StaleTokenError, TokenStoreError) as error:
                note = str(error)
            return True

        fields = {"Name": safe_text(name), "May": right}
        view = View(
            [
                Section(_NEW),
                Lines([""]),
                Facts({**fields, "Token": Cell(issued.text, role="owner")}, indent="  "),
                Lines(
                    [
                        "",
                        "  Copy the token and paste it on the sign-in page of the dashboard.",
                        "  The token is shown only now. Nobody can read it later.",
                        "  It must be used for the first time within ten minutes.",
                        "",
                        Cell("  Waiting for the first sign-in…", role="low"),
                    ]
                ),
            ]
        )
        Page(view, color=self.color).watch(done)
        if note == _SIGNED_IN:
            signed_in = View([Section(_NEW), Lines([""]), Facts(fields, indent="  "), Lines(["", Cell(f"  {_SIGNED_IN}", role="done")])])
            Page(signed_in, color=self.color).choose(first=False, scroll_view=True)
            return ""
        return note
