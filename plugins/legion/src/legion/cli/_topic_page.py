from collections.abc import Callable
from functools import partial

from legion.reports._channel_view import (
    PURPOSES,
    ARROWS,
    carried_purposes,
    failed_actions,
    failed_changes,
    field,
    guardian_text,
    orders_cell,
    places,
    purpose_actions,
    repository_text,
    stopped_text,
    topic_label,
    command_note,
)
from legion.reports._inbox_view import guardian_names
from legion.cli._page_helpers import (
    CHANNEL_REFRESH,
    PageStep,
    attempt,
    choose_option,
    read_name,
    row_of,
)
from legion.cli._repository_prompt import RepositoryPrompt
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.console._text_page import TextPage
from legion.host._channel_client import ChannelClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import (
    ChannelOverview,
    orders_count_note,
    Pick,
    TopicChange,
    TopicStatus,
)
from legion.services.post.letters import PostError

_TEXTS = {
    "what_to_send": ("What to send", "Only messages that fit are sent. Empty means everything."),
    "what_comes_in": ("What comes in", "What people usually send here. Empty is fine."),
}
_ORDERS_HELP = "Deleting a Telegram message leaves its order in effect, so edit it or switch Orders off. Programs on this computer that run as you can give orders in your name."


class TopicPage:
    # One place of a channel: its name and what it is used for.

    def __init__(self, client: ChannelClient, guardians: GuardianStore, repositories: RepositoryPrompt, *, color: bool) -> None:
        self.client = client
        self.guardians = guardians
        self.repositories = repositories
        self.color = color

    def show(self, channel_id: str, topic_id: str | None) -> str:
        # Return what the page before should say.
        selected = message = ""
        orders = False
        while True:
            topic = self._find(channel_id, topic_id)
            allowed = topic is not None and topic.orders
            if orders and not allowed and not message:
                message = "Orders are off."
            orders = allowed
            page = self._page(channel_id, topic_id, message)
            if not page.groups:
                return str(page.view.note)
            action = page.choose(first=False, selected=selected, reload=partial(self._page, channel_id, topic_id, message), every=CHANNEL_REFRESH)
            if action is None:
                return ""
            step = action() or PageStep()
            if step.left:
                return step.message
            selected, message = step.selected or row_of(page.groups, action), step.message

    def _page(self, channel_id: str, topic_id: str | None, message: str) -> Page[PageStep]:
        channel = self.client.find(channel_id)
        if channel is None:
            return Page(View([Section("Channel")], note="This channel was deleted."), color=self.color)
        topic = self._place(channel, topic_id)
        if topic is None:
            return Page(View([Section(channel.channel.name)], note="This topic was deleted."), color=self.color)
        title = [Cell(channel.channel.name, role="channel"), Cell(" / "), Cell(topic_label(channel, topic))]
        return Page(View([Section(Cell(parts=title))], note=message), self._groups(channel, topic), color=self.color)

    @staticmethod
    def _place(channel: ChannelOverview, topic_id: str | None) -> TopicStatus | None:
        return next((item for item in places(channel) if item.id == topic_id), None)

    def _find(self, channel_id: str, topic_id: str | None) -> TopicStatus | None:
        channel = self.client.find(channel_id)
        return self._place(channel, topic_id) if channel else None

    def _groups(self, channel: ChannelOverview, topic: TopicStatus) -> list[ActionGroup[PageStep]]:
        names = guardian_names(self.guardians)
        groups = []
        if topic.id is not None:
            rename = Action("name", field("Name"), partial(self.rename, channel.id, topic), [Cell(topic.name)], enter="Change")
            groups.append(ActionGroup([rename], "Topic"))
        groups.append(ActionGroup(self._settings(channel, topic, names), "Used for"))
        changes = [entry for entry in failed_changes(channel) if entry.topic == topic.id and topic.id is not None]
        if changes:
            groups.append(ActionGroup(failed_actions(channel, changes, partial(self.resend, channel.id)), "Failed changes"))
        actions = []
        if topic.receives_text(channel.channel, stopped=topic.stopped):
            actions.append(Action("test", Cell("Send a test message", role="hint"), partial(self.test, channel, topic), enter="Send"))
        if topic.id is not None:
            actions.append(Action("delete", Cell("Delete this topic", role="danger"), partial(self.delete, channel, topic), enter="Delete"))
        if actions:
            groups.append(ActionGroup(actions, "Actions"))
        return groups

    def _settings(self, channel: ChannelOverview, topic: TopicStatus, names: dict[str, str]) -> list[Action[PageStep]]:
        def row(key: str, label: str, value: Cell, run: Callable[[], PageStep]) -> Action[PageStep]:
            return Action(key, field(label), run, [value], enter="Change")

        purpose = Cell(f"{ARROWS[topic.purpose]}{PURPOSES[topic.purpose]}") if topic.purpose else Cell("not used yet", role="muted")
        rows = [row("purpose", "Purpose", purpose, partial(self.choose_purpose, channel.id, topic.id))]
        guardians = Cell(guardian_text(topic, names), role="guardian" if topic.guardians else "muted")
        repository = Cell(
            ", ".join(sorted(map(str, topic.repositories))) if topic.repositories else repository_text(topic).removesuffix(" repository"),
            role="id" if topic.repositories else "muted",
        )
        if topic.purpose == "talk":
            rows.append(row("guardian", "Guardian", guardians, partial(self.choose_guardian, channel.id, topic.id)))
            rows.append(row("repository", "Repository", repository, partial(self.choose_repository, channel.id, topic)))
            if topic.orders or not topic.stopped:
                switch = self.withdraw_orders if topic.orders else self.allow_orders
                value = orders_cell() if topic.orders else Cell("off", role="muted")
                rows.append(Action("orders", field("Orders"), partial(switch, channel.id, topic.id), [value], enter="Change", help=_ORDERS_HELP))
        elif topic.purpose == "follow":
            rows.append(row("repository", "Repository", repository, partial(self.choose_repositories, channel.id, topic.id)))
            rows.append(row("guardians", "Guardians", guardians, partial(self.choose_guardians, channel.id, topic.id)))
            rows.append(self._text_row(channel.id, topic, "what_to_send", "everything"))
        elif topic.purpose == "leave":
            rows.append(row("repository", "Repository", repository, partial(self.choose_repository, channel.id, topic)))
            rows.append(self._text_row(channel.id, topic, "what_comes_in", "empty"))
        if stopped := stopped_text(topic):
            rows.append(Action("stopped", field(""), None, [Cell(stopped, role="low")]))
        if topic.id is not None and (note := command_note(channel, "topic_add", topic.id) or command_note(channel, "topic_update", topic.id)):
            rows.append(Action("waiting", field("Channel"), None, [Cell(note, role="low")]))
        return rows

    def _text_row(self, channel_id: str, topic: TopicStatus, name: str, empty: str) -> Action[PageStep]:
        text = getattr(topic, name)
        value = Cell(text) if text else Cell(empty, role="muted")
        return Action(name, field(_TEXTS[name][0]), partial(self.edit_text, channel_id, topic, name), [value], enter="Change")

    def _change(self, channel_id: str, topic_id: str | None, change: TopicChange) -> str:
        return attempt(partial(self.client.change_topic, channel_id, topic_id, change))

    def rename(self, channel_id: str, topic: TopicStatus) -> PageStep:
        def save(name: str) -> None:
            self.client.change_topic(channel_id, topic.id, TopicChange(name=name))

        read_name("Topic name", topic.name, save, color=self.color)
        return PageStep()

    def choose_purpose(self, channel_id: str, topic_id: str | None) -> PageStep:
        channel = self.client.find(channel_id)
        topic = self._place(channel, topic_id) if channel else None
        if channel is None or topic is None:
            return PageStep()
        page = Page(View([Section("What is it for?")]), [ActionGroup(purpose_actions(carried_purposes(channel)))], color=self.color)
        choice = page.choose(first=False, selected=topic.purpose or "")
        purpose = choice() if choice is not None else None
        return self.set_purpose(channel_id, topic_id, purpose) if purpose else PageStep()

    def set_purpose(self, channel_id: str, topic_id: str | None, purpose: str) -> PageStep:
        # A purpose is saved together with what it needs. Leaving before that changes nothing.
        topic = self._find(channel_id, topic_id)
        if topic is None or topic.purpose == purpose:
            return PageStep()
        change = TopicChange.model_validate({"purpose": purpose})
        if purpose == "talk":
            names = guardian_names(self.guardians)
            if not names:
                return PageStep("There is no Guardian yet.")
            guardian = choose_option("Which Guardian?", names, color=self.color)
            if guardian is None:
                return PageStep()
            return PageStep(self._change(channel_id, topic_id, change.model_copy(update={"guardians": Pick(action="only", value=guardian)})))
        if purpose == "leave":
            self.repositories.ask(lambda path: self.client.change_topic(channel_id, topic_id, change.model_copy(update={"repositories": Pick(action="only", value=str(path))})))
            return PageStep()
        return PageStep(self._change(channel_id, topic_id, change))

    def choose_guardian(self, channel_id: str, topic_id: str | None) -> PageStep:
        names = guardian_names(self.guardians)
        if not names:
            return PageStep("There is no Guardian yet.")
        guardian = choose_option("Which Guardian?", names, color=self.color)
        return PageStep(self._change(channel_id, topic_id, TopicChange(guardians=Pick(action="only", value=guardian))) if guardian else "")

    def choose_repository(self, channel_id: str, topic: TopicStatus) -> PageStep:
        # One repository. A talk topic can also take any.
        if topic.purpose == "talk":
            choice = choose_option("Which repository?", {"any": "Any repository", "folder": "Enter a folder"}, color=self.color)
            if choice is None:
                return PageStep()
            if choice == "any":
                return PageStep(self._change(channel_id, topic.id, TopicChange(repositories=Pick(action="any"))))
        self.repositories.ask(lambda path: self.client.change_topic(channel_id, topic.id, TopicChange(repositories=Pick(action="only", value=str(path)))))
        return PageStep()

    def choose_guardians(self, channel_id: str, topic_id: str | None) -> PageStep:
        # Any Guardian, or the ticked ones.
        selected = ""
        while True:
            topic = self._find(channel_id, topic_id)
            if topic is None:
                return PageStep()
            chosen = topic.guardians
            change = partial(self._change, channel_id, topic_id)
            actions = [Action("any", Cell(f"{'✓' if chosen is None else '–'} Any Guardian"), partial(change, TopicChange(guardians=Pick(action="any"))), enter="Choose")]
            for key, name in guardian_names(self.guardians).items():
                held = chosen is not None and key in chosen
                pick = Pick(action="remove" if held else "add", value=key)
                label = Cell(f"{'✓' if held else '–'} {name}", role="guardian" if held else "muted")
                actions.append(Action(f"guardian:{key}", label, partial(change, TopicChange(guardians=pick)), enter="Change"))
            groups = [ActionGroup(actions)]
            action = Page(View([Section("Which Guardians?")]), groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return PageStep()
            selected = row_of(groups, action)
            if message := action():
                return PageStep(message)

    def choose_repositories(self, channel_id: str, topic_id: str | None) -> PageStep:
        # Any repository, or the listed ones.
        while True:
            topic = self._find(channel_id, topic_id)
            if topic is None:
                return PageStep()
            chosen = topic.repositories
            change = partial(self._change, channel_id, topic_id)
            actions = [Action("any", Cell(f"{'✓' if chosen is None else '–'} Any repository"), partial(change, TopicChange(repositories=Pick(action="any"))), enter="Choose")]
            for path in sorted(chosen or ()):
                remove = TopicChange(repositories=Pick(action="remove", value=str(path)))
                actions.append(Action(str(path), Cell(f"✓ {path}", role="id"), partial(change, remove), enter="Remove"))
            actions.append(Action("add", Cell("Add a repository", mark="add", role="add"), partial(self._add_repository, channel_id, topic_id), enter="Add"))
            action = Page(View([Section("Which repositories?")]), [ActionGroup(actions)], color=self.color).choose(first=False)
            if action is None:
                return PageStep()
            if message := action():
                return PageStep(message)

    def _add_repository(self, channel_id: str, topic_id: str | None) -> str:
        self.repositories.ask(lambda path: self.client.change_topic(channel_id, topic_id, TopicChange(repositories=Pick(action="add", value=str(path)))))
        return ""

    def edit_text(self, channel_id: str, topic: TopicStatus, name: str) -> PageStep:
        title, explanation = _TEXTS[name]

        def save(draft: str) -> None:
            self.client.change_topic(channel_id, topic.id, TopicChange.model_validate({name: draft.strip()}))

        TextPage(title, explanation, getattr(topic, name) or "", color=self.color).edit(save=save)
        return PageStep()

    def allow_orders(self, channel_id: str, topic_id: str | None) -> PageStep:
        note = ""
        while True:
            channel = self.client.find(channel_id)
            topic = self._place(channel, topic_id) if channel else None
            if channel is None or topic is None or topic.purpose != "talk" or topic.stopped:
                return PageStep(note)
            facts = {
                "Channel": Cell(f"{channel.channel.name} / {topic_label(channel, topic)}", role="channel"),
                "Guardian": Cell(guardian_text(topic, guardian_names(self.guardians)), role="guardian"),
                "Repository": Cell(", ".join(sorted(map(str, topic.repositories or ()))) or "any repository", role="id"),
            }
            warning = "Anyone who controls this channel can give orders in your name, including approving a merge or other dangerous work."
            if not confirm_danger(DangerBox("Allow orders?", facts, warning, "allow orders"), color=self.color, note=note):
                return PageStep()
            try:
                self.client.allow_orders(channel_id, topic_id, topic.revision)
            except PostError as error:
                if error.code != "conflict":
                    return PageStep(str(error))
                note = str(error)  # The box comes again with what the topic is now.
                continue
            allowed = self._find(channel_id, topic_id)
            if allowed is None or allowed.orders_at is None:
                return PageStep("Orders are off.")
            return PageStep(f"Orders are on. {orders_count_note(allowed.orders_at)}")

    def withdraw_orders(self, channel_id: str, topic_id: str | None) -> PageStep:
        # The page reads the topic again and says what it finds.
        return PageStep(attempt(partial(self.client.withdraw_orders, channel_id, topic_id)))

    def resend(self, channel_id: str, entry: str) -> PageStep:
        return PageStep(attempt(partial(self.client.resend, channel_id, entry), "Sent again"))

    def test(self, channel: ChannelOverview, topic: TopicStatus) -> PageStep:
        waits = "" if channel.state == "connected" else " It waits for the program."
        done = f"Queued a test message for {topic_label(channel, topic)}.{waits}"
        return PageStep(attempt(partial(self.client.send_test, channel.id, topic.id, channel.channel.mode), done))

    def delete(self, channel: ChannelOverview, topic: TopicStatus) -> PageStep:
        facts = {"Topic": Cell(topic.name), "Channel": Cell(channel.channel.name, role="channel")}
        if not confirm_danger(DangerBox("Delete this topic?", facts, "This cannot be undone.", "delete"), color=self.color):
            return PageStep()
        assert topic.id is not None
        message = attempt(partial(self.client.remove_topic, channel.id, topic.id))
        return PageStep(message or "Deleted the topic", left=not message)
