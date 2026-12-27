from contextlib import suppress

from legion.console import (
    Action,
    Cell,
    Facts,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.host._channel_client import ChannelClient
from legion.services.post.channels import Kind, PairPage
from legion.services.post.letters import PostError


class PairPageFlow:
    def __init__(self, client: ChannelClient, kind: Kind, *, color: bool) -> None:
        self.client = client
        self.kind = kind
        self.color = color

    def show(self, fields: View, values: dict[str, str], *, name: str, replace: str | None = None) -> PairPage | None:
        page = self.client.pair(action="start", kind=self.kind.id, name=name, replace=replace, values=values)
        try:
            while page.step != "connected":
                if page.step == "error":
                    raise PostError(page.text)
                if page.step == "packages":
                    view = View([fields.pieces[0], Lines(["This channel needs these Python packages.", "uv also installs the packages that these need.", *page.packages])])
                    actions = [Action("yes", Cell("Yes"), lambda: True), Action("no", Cell("No"), lambda: False)]
                    choice = Page(view, [ActionGroup(actions, "Install the packages?")], color=self.color).choose(first=False, scroll_view=True)
                    if not choice or not choice():
                        return None
                    page = self.client.pair(action="install", session=page.session)
                elif page.step == "confirm":
                    view = View([*fields.pieces, Facts({"Account": page.address, "Code sent by": page.person, "Place": page.place}, indent="  ")])
                    actions = [
                        Action("yes", Cell("Yes, connect"), lambda: "confirm", [Cell("Only this person can write to Legion here")]),
                        Action("no", Cell("No"), lambda: "again", [Cell("Nothing is connected. You get a new code")]),
                    ]
                    choice = Page(view, [ActionGroup(actions, "Is this you?")], color=self.color).choose(first=False, scroll_view=True)
                    if not choice:
                        return None
                    page = self.client.pair(action=choice() or "cancel", session=page.session)
                else:
                    changed = self.wait(fields, page)
                    if not changed:
                        return None
                    page = changed
            return page
        finally:
            if page.step != "connected":
                with suppress(PostError):
                    self.client.pair(action="cancel", session=page.session)

    def wait(self, fields: View, page: PairPage) -> PairPage | None:
        result = None

        def changed() -> bool:
            nonlocal result
            try:
                current = self.client.pair(action="confirm" if page.step == "locked" else "poll", session=page.session)
            except PostError as error:
                current = PairPage(session=page.session, step="error", text=str(error))
            if current == page:
                return False
            result = current
            return True

        view = View([*fields.pieces, Lines([page.shown, page.text or "Connecting…"])])
        if page.code:
            view = View(
                [
                    *fields.pieces,
                    Lines([page.shown]),
                    Section("Your code"),
                    ListPiece([], [[Cell(page.code)]]),
                    Lines([page.instructions, "It works once, for 10 minutes.", "", page.text]),
                ]
            )
        Page(view, color=self.color).watch(changed)
        return result
