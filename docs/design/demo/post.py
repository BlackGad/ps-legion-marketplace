"""Channels in the demo: screens for `legion`, plain commands for scripts. General code: it never names a channel."""
import secrets
from dataclasses import asdict, replace

from rich.markup import escape
from rich.text import Text

import click

import look
from channels import CHANNELS
from channels._contract import Channel
from guardians import ask_guardian, unique
from sessions import Memory
from state import FILE as FILE
from state import Letter as Letter
from state import OldIds, Place, State


def stop(text: str) -> None:
    raise click.ClickException(text)


def wait(text: str, seconds: float) -> None:
    look.wait(text, seconds)


# ---------- pair: connection and security ----------


def ask_key(channel: Channel) -> None:
    needs_help = []

    def have_it() -> None:
        needs_help[:] = [look.choose(channel.key_question, {"no": "No, help me create one", "yes": f"Yes, I have the {channel.key_name.lower()}"}) == "no"]

    def key() -> None:
        if needs_help[0]:
            look.steps(channel.key_steps, f"Get your {channel.key_name.lower()}")
        look.secret(f"{channel.key_name} (invented text only):")

    look.walk(have_it, key)


def prove(channel: Channel) -> str:
    state = State.load()
    wait("Checking it…", 1.2)
    address, number = channel.demo_address, 2
    while address in state.pairs:
        address, number = f"{channel.demo_address}{number}", number + 1
    look.good(f"Found [sandy_brown]{address}[/]")
    code = f"/pair {secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
    look.show()
    look.box(f"{channel.code_hint.format(address=address)}\n\n[bold green]{code}[/]\n\n[bright_black]The code works once, for five minutes.[/]", "Prove it's you")
    wait("Waiting for your code…  (demo: it arrives by itself)", 3)
    look.good(f"Code received from [bold]{channel.demo_sender}[/]")
    if not look.yes("Is this you?"):
        look.bad(f"Then it isn't connected. Check the {channel.key_name.lower()} and try again.")
        look.pause("Press any key to go back")
        raise look.Back
    state.pairs[address] = channel.id
    state.add(address)
    look.good(f"Paired with [sandy_brown]{address}[/]")
    return address


ABILITIES = {"incoming": "It sends messages to Legion", "outgoing": "It receives messages from Legion", "topics": "It has topics"}


def ask_abilities(name: str, ticked: list[str]) -> list[str]:
    start = len(look.page)
    while True:
        can = look.tick(f"What can {name} do?", ABILITIES, ticked)
        if {"incoming", "outgoing"} & set(can):
            return can
        look.rewind(start)
        look.bad("It must send messages, receive them, or both.")
        ticked = can


def ask_program(channel: Channel) -> str:
    look.quiet("It runs by itself: Legion doesn't start or stop it. It talks to Legion on this computer.")
    pairs = State.load().pairs
    return look.write(channel.key_question, channel.demo_address if channel.demo_address not in pairs else "", unique(pairs)).strip()


def show_new_key(channel: Channel, name: str) -> None:
    lines = "address   http://channel.example\nkey       ps-<demo key>"
    look.box(f"{channel.code_hint.format(address=name)}\n\n[bold green]{lines}[/]\n\n[bright_black]The key is shown only now and opens only this channel.[/]", "A key for your program")


def prove_program(channel: Channel, name: str, can: list[str]) -> str:
    """Legion makes the key, the program connects with it, and the person agrees."""
    show_new_key(channel, name)
    wait(f"Waiting until {name} connects…  (demo: it connects by itself)", 4)
    look.good(f"[sandy_brown]{name}[/] connected with this key.")
    for ability in can:
        look.show(f"  {ABILITIES[ability]}")
    if not look.yes("Is this your program?"):
        look.bad("Then it isn't connected, and the key no longer works.")
        look.pause("Press any key to go back")
        raise look.Back
    state = State.load()
    state.pairs[name], state.abilities[name] = channel.id, can
    state.add(name)
    look.good(f"Paired with [sandy_brown]{name}[/]")
    return name


def do_pair(channel: Channel) -> str:
    found = []
    if channel.legion_makes_key:
        names, can = [], [["incoming", "outgoing"]]
        look.walk(lambda: names.append(ask_program(channel)), lambda: can.append(ask_abilities(names[-1], can[-1])), lambda: found.append(prove_program(channel, names[-1], can[-1])))
        return found[0]
    look.walk(lambda: ask_key(channel), lambda: found.append(prove(channel)))
    return found[0]


# ---------- one topic: its settings ----------

PURPOSES = {"talk": "Talk with a Guardian", "follow": "Follow the work", "mail": "Leave messages for a repository"}


def ask_repo(any_word: str = "", current: str = "") -> str:
    """`any_word` says what leaving it empty means; without it a path is needed."""
    return look.folder(f"Absolute demo folder{f' (empty = {any_word})' if any_word else ''}:", current, bool(any_word))


def ask_repos(repos: list[str]) -> list[str]:
    start = len(look.page)
    while True:
        look.rewind(start)
        if not repos:
            new = ask_repo("any")
            return [new] if new else []
        ticked = look.tick("Which repositories? Nothing ticked means any.", {repo: f"{look.short(repo)}   {repo}" for repo in repos}, repos, "+ Another repository")
        if "+" not in ticked:
            return ticked
        look.rewind(start)
        try:
            new = ask_repo()
            repos = [*ticked[:-1], *([new] if new not in ticked else [])]
        except look.Back:
            continue


def ask_send(current: str) -> str:
    look.quiet("In your own words. A Guardian reads it and decides which of its messages fit.\nFor example: releases and anything that is broken. Empty means everything.")
    return look.write("What should be sent here?", current)


def fits(purpose: str, channel: Channel) -> bool:
    return channel.outgoing if purpose == "follow" else channel.incoming


def ask_purpose(place: Place, channel: Channel) -> Place:
    """The purpose and the one thing it can't do without."""
    notes = {"talk": "you write, it answers here", "follow": "Guardians send here what you ask for", "mail": "whoever works there next reads them"}
    names = {**PURPOSES, **({} if channel.outgoing else {"talk": "Tell a Guardian"})}
    options = {key: f"{name}   {notes[key] if channel.outgoing or key == 'mail' else 'it gets everything that comes in'}" for key, name in names.items() if fits(key, channel)}
    new = Place(place.id, place.address, place.topic)

    def purpose() -> None:
        new.purpose = look.choose(f"What is this {'topic' if place.topic else 'channel'} for?", options, new.purpose or place.purpose)

    def details() -> None:
        if new.purpose == "talk":
            new.guardians, new.repos = [ask_guardian("Which Guardian?")], []
        elif new.purpose == "mail":
            new.guardians, new.repos = [], [ask_repo()]
        else:
            new.guardians, new.repos = [], ask_repos([])

    look.walk(purpose, details)
    return new


def allow_orders(place: Place) -> bool:
    name = f"{place.address} / {place.topic or 'all messages'} · {place.guardians[0]} · {place.repos[0] if place.repos else 'any repository'}"
    look.box(Text(f"{name}\n\nAnyone who controls this channel can give orders in your name, including approving a merge or other dangerous work."), "Allow orders?", "red")
    return look.write("Type yes to allow orders:") == "yes"


def test_message(state: State, place: Place) -> None:
    action = look.choose("Simulate an incoming message", {
        "fresh": "Send Hello Post",
        "old": "Send a message written before the topic changed",
        "reply": "Reply to a message from before the topic changed",
        "wrong": "Send from an unpaired writer",
        **({"voice": "Send an unclear voice message", "current": "Reply to the last Guardian message"} if place.purpose == "talk" else {}),
    })
    if action == "wrong":
        look.quiet("Post drops the message without answering the writer.")
    elif action == "voice":
        look.quiet("I heard something about merging shop 7. I’m not sure what you meant.")
        answer = look.write("To merge shop 7, say “green mountain”. To leave it, say “stop”:")
        if answer == "green mountain" and not place.orders:
            look.quiet("Orders are off here. Approve in the Guardian’s session on the computer.")
        elif answer == "green mountain":
            look.box(Text(state.incoming(place, "Approve merge shop 7")), "Post")
        else:
            look.quiet("No merge was approved.")
    else:
        response = state.incoming(place, "Hello Post", stale=action in ("old", "reply") and bool(place.revision),
                                  reply_to=place.last_writer if action == "current" else "")
        look.box(Text(response), "Post")
    look.pause("Press any key to go back")


def rows_of(place: Place, channel: Channel) -> dict[str, list[look.Parts]]:
    def values(names: list[str], kind: str) -> look.Parts:
        return [(kind, ", ".join(names))] if names else [("quiet", "any")]

    row = lambda name, value: [[("", name)], value]
    rows = {"purpose": row("Purpose", [("", PURPOSES[place.purpose] if channel.outgoing or place.purpose == "mail" else "Tell a Guardian")])}
    if place.topic:
        rows["name"] = row("Name", [("", place.topic)])
    if place.purpose != "mail":
        rows["guardian"] = row("Guardian", values(place.guardians, "guardian"))
    rows["repo"] = row("Repository", values(place.repos, "repo"))
    if place.purpose == "follow":
        rows["send"] = row("What to send", [("", place.send)] if place.send else [("quiet", "everything")])
    if place.purpose == "talk" and channel.orders:
        rows["orders"] = row("You can give orders", [("danger", "yes")] if place.orders else [("", "no")])
    return rows


def ask_topic_name(address: str, current: str = "") -> str:
    def check(value: str):
        value = value.strip()
        return "Give it a name." if not value else "This topic already exists." if value != current and State.load().find(address, value) else True

    return look.write("Name of the topic:", current, check)


def place_screen(place_id: str) -> None:
    start, news, part = len(look.page), None, None
    while True:
        look.rewind(start)
        state = State.load()
        place = state.place(place_id)
        channel = state.channel(place.address)
        if not place.purpose:
            prepared = state.prepared.get(place.id)
            if prepared:
                look.show(Text("Prepared: " + "".join(value for _, value in look.used_for(prepared))))
                if not look.yes(f"Allow this purpose for {place.address} / {place.topic or 'all messages'}?", default=False):
                    return
                state.prepared.pop(place.id)
                state.replace(replace(prepared, waiting=False))
            else:
                state.replace(ask_purpose(place, channel))
            news = "Ready."
            continue
        if news:
            look.good(news)
            look.show()
        news = None
        title: look.Parts = ([("", f"Topic “{place.topic}” in ")] if place.topic else []) + [("channel", place.address), ("quiet", f", {channel.name}")]
        actions = {**({"allow": "Review what a script prepared"} if place.id in state.prepared else {}),
                   "test": "Send a test message", **({"remove": "! Remove this topic"} if place.topic else {})}
        part = look.settings(title, rows_of(place, channel), actions, part)
        look.rewind(start)
        try:
            if part == "test":
                test_message(state, place)
            elif part == "allow":
                prepared = state.prepared[place.id]
                look.show(Text("Prepared: " + "".join(value for _, value in look.used_for(prepared))))
                if look.yes(f"Allow this purpose for {place.address} / {place.topic or 'all messages'}?", default=False):
                    state.prepared.pop(place.id)
                    state.replace(replace(prepared, waiting=False))
                part = "purpose"
            elif part == "remove":
                if look.yes(f"Remove the topic “{place.topic}” from Legion?", default=False):
                    state.end_orders(place)
                    state.prepared.pop(place.id, None)
                    state.places.remove(place)
                    state.save()
                    return
            else:
                had_orders = place.orders
                new = change(place, part, channel)
                state.replace(new)
                news = "Saved. Orders ended here." if had_orders and not state.place(place.id).orders else "Saved."
        except look.Back:
            continue


def change(place: Place, part: str, channel: Channel) -> Place:
    """One setting changed."""
    if part == "name":
        name = ask_topic_name(place.address, place.topic)
        wait("Renaming the topic…", 1)
        return replace(place, topic=name)
    if part == "purpose":
        return ask_purpose(place, channel)
    if part == "guardian" and place.purpose == "talk":
        guardian = ask_guardian("Which Guardian?", place.guardians[0])
        return replace(place, guardians=[guardian], orders=place.orders and guardian == place.guardians[0])
    if part == "guardian":
        names = Memory.load().guardians
        return replace(place, guardians=look.tick("Which Guardians? Nothing ticked means any.", {name: name for name in names}, place.guardians))
    if part == "repo":
        if place.purpose == "follow":
            return replace(place, repos=ask_repos(place.repos))
        repo = ask_repo("any" if place.purpose == "talk" else "", (place.repos or [""])[0])
        return replace(place, repos=[repo] if repo else [])
    if part == "send":
        return State.load().with_send(place, ask_send(place.send))
    if part == "orders":
        if not place.orders and not allow_orders(place):
            raise look.Back
        return replace(place, orders=not place.orders)
    return replace(place, waiting=False)


# ---------- channels ----------


def new_topic(address: str) -> None:
    start = len(look.page)
    look.quiet("A topic keeps one subject apart, for example one for each repository or Guardian.")
    name = ask_topic_name(address)
    wait(f"Creating the topic “{name}”…", 1)
    place = State.load().add(address, name)
    look.rewind(start)
    place_screen(place.id)


def channel_screen(address: str) -> None:
    start, selected = len(look.page), None
    while True:
        look.rewind(start)
        state = State.load()
        channel = state.channel(address)
        phase = state.changing_keys.get(address, "active")
        key_notes = {"active": "active", "off": "off · the replacement expired", "overlap": "both keys work until the new one is used",
                     "stopped": "old key stopped · waiting for the new one"}
        look.box(Text(f"Type       {channel.name}\nAbilities  {', '.join([*channel.permissions, *(['topics'] if channel.topics else [])])}\nKey state  {key_notes[phase]}\nFailed     {len(state.failed.get(address, []))}"), escape(address))
        topics = {f"topic {place.id}": look.place_name(state, place) for place in state.of(address)}
        actions = {**topics, **({"new": "+ Add a topic"} if channel.topics else {}),
                   **({"abilities": "Change what it can do"} if channel.legion_makes_key else {}),
                   "key": "~ Make a new key" if channel.legion_makes_key else "~ Change bot token",
                   **({"connect": "~ Simulate first use of the new key", "expire": "~ Simulate the unused key expiring"} if phase in ("overlap", "stopped") else {}),
                   "~failed": "~ Show failed deliveries", "check": "~ Check the connection",
                   **({"stop": "! Stop the old key now"} if phase == "overlap" else {}),
                   **({"single": "! Use it for one thing…"} if any(place.topic for place in state.of(address)) else {}),
                   "remove": "! Remove this channel"}
        selected = look.choose("Channel settings", actions, selected if selected in actions else None)
        look.rewind(start)
        try:
            if selected.startswith("topic "):
                place_screen(selected.removeprefix("topic "))
            elif selected == "new":
                new_topic(address)
            elif selected == "abilities":
                change_abilities(address)
            elif selected == "key":
                change_key(state, address, channel)
            elif selected in ("connect", "expire", "stop"):
                if selected != "stop" or look.yes(f"Stop the old key of {address} now?", default=False):
                    state.changing_keys[address] = ("stopped" if selected == "stop" else
                                                    "off" if selected == "expire" and phase == "stopped" else "active")
                    state.save()
            elif selected == "single":
                use_for_one_thing(address, channel)
            elif selected == "~failed":
                look.box(Text("\n".join(state.failed.get(address, [])) or "No failed deliveries."), "Failed deliveries")
                look.pause("Press any key to go back")
            elif selected == "check":
                look.quiet("Demo channel checked. No connection was opened.")
                look.pause("Press any key to go back")
            elif look.yes(f"Remove {address} and everything set up in it?", default=False):
                do_unpair(address)
                return
        except look.Back:
            continue


def change_key(state: State, address: str, channel: Channel) -> None:
    reason = look.choose(f"Change the {'key' if channel.legion_makes_key else 'token'} of {address}?", {
        "routine": "Just changing it", "lost": "! It was lost or somebody got it",
    })
    if reason == "lost":
        topics = ", ".join(f"{look.place_name(state, place)} ({', '.join(place.guardians) or 'any Guardian'} · {', '.join(place.repos) or 'any repository'})" for place in state.of(address))
        if not look.yes(f"Stop the old key and end orders in {address}: {topics}?", default=False):
            return
        for place in state.of(address):
            state.end_orders(place)
        state.changing_keys[address] = "stopped"
        state.save()
    if channel.legion_makes_key:
        if reason == "routine":
            state.changing_keys[address] = "overlap"
            state.save()
        show_new_key(channel, address)
        look.pause("Press any key to go back")
        return
    look.secret("New bot token (invented text only):")
    if not look.yes(f"The demo provider found {address}. Is this a token for the same bot?", default=False):
        look.bad("Token refused. It must be for the same bot.")
    else:
        state.changing_keys[address] = "active"
        state.save()
        look.good("Replacement accepted. The old token stopped.")
    look.pause("Press any key to go back")


def change_abilities(address: str) -> None:
    state = State.load()
    can = ask_abilities(address, state.abilities[address])
    if "topics" not in can and any(place.topic for place in state.of(address)):
        look.bad("It still has topics here. First pick “Use it for one thing”.")
        return look.pause("Press any key to go back")
    state.abilities[address] = can
    lost = [place for place in state.of(address) if place.purpose and not fits(place.purpose, state.channel(address))]
    for place in lost:
        state.end_orders(place)
        state.places[state.places.index(place)] = Place(place.id, address, place.topic, revision=place.revision + 1)
    state.save()
    if lost:
        look.bad(f"Not used any more, because the program can't do it now: {', '.join(look.place_name(state, place) for place in lost)}")
        look.pause("Press any key to go back")


def use_for_one_thing(address: str, channel: Channel) -> None:
    """Nothing changes until the last yes."""
    start, picked = len(look.page), {}

    def purpose() -> None:
        picked["main"] = ask_purpose(State.load().find(address, None), channel)

    def sure() -> None:
        topics = [f"“{place.topic}”   {look.rich(look.used_for(place))}" for place in State.load().of(address) if place.topic]
        look.box("\n".join([*topics, "", f"[sandy_brown]{address}[/] is then used only to {look.rich(look.used_for(picked['main']))}"]), "These topics are removed", "red")
        if not look.yes("Remove them?", default=False):
            raise look.Back

    look.walk(purpose, sure)
    state = State.load()
    for place in state.of(address):
        state.end_orders(place)
        state.prepared.pop(place.id, None)
    state.places = [place for place in state.places if place.address != address or not place.topic]
    state.replace(picked["main"])
    look.rewind(start)
    place_screen(picked["main"].id)


def do_unpair(address: str) -> None:
    state = State.load()
    for place in state.of(address):
        state.end_orders(place)
        state.prepared.pop(place.id, None)
    state.places = [place for place in state.places if place.address != address]
    state.changing_keys.pop(address, None)
    state.failed.pop(address, None)
    del state.pairs[address]
    state.abilities.pop(address, None)
    state.save()
    look.good(f"{address} and its key are removed.")


def add_channel(back: str = "← Back", top: int | None = None) -> None:
    """`top` is where the page starts for the new channel, when there is an introduction above the question."""
    options = {item.id: f"{item.name}   {item.summary}" for item in CHANNELS.values()}
    start = len(look.page)
    while True:
        look.rewind(start)
        channel = CHANNELS[look.choose("Which channel do you want to connect?", options, back=back)]
        look.rewind(start)
        try:
            address = do_pair(channel)
        except look.Back:
            continue
        look.rewind(start if top is None else top)
        return place_screen(State.load().find(address, None).id)


def try_routing() -> None:
    picked, start = {}, len(look.page)

    def guardian() -> None:
        picked["guardian"] = ask_guardian("Which Guardian sends a message?")

    def repo() -> None:
        picked["repo"] = ask_repo("none") or None

    def ids() -> str | None:
        who, repo = picked["guardian"], picked["repo"]
        state = State.load()
        picked['version'] = state.version(who, repo)
        choices = state.choices(who, repo)
        picked["ids"] = []
        if not choices:
            return "skipped"
        look.quiet(f"This is all {who} sees{' in ' + look.short(repo) if repo else ' outside a repository'}. Play {who}: tick what fits the message.")
        picked["ids"] = look.tick("What to send", {key: f"{key}   {text}" for key, text in choices.items()}, [])

    look.walk(guardian, repo, ids)
    look.rewind(start)
    state = State.load()
    look.show(f"[bold sky_blue1]{picked['guardian']}[/] sends a message" + (f" about [orchid1]{look.short(picked['repo'])}[/]" if picked["repo"] else "") + (f" with the ids {', '.join(picked['ids'])}" if picked["ids"] else "") + ".\n")
    try:
        found = state.route(**picked)
    except OldIds:
        look.bad('Topic list changed. Read the current list and choose again.')
        look.show(Text(str(state.choices(picked['guardian'], picked['repo']))))
        return look.pause('Press any key to go back')
    for place in found:
        look.good(f"[sandy_brown]{place.address}[/] {look.place_name(state, place)}   {look.rich(look.used_for(place))}")
    if not found:
        look.bad("It is sent nowhere, and the Guardian is told so.")
    look.pause("Press any key to go back")


def menu(leave: str = "Exit") -> None:
    start = len(look.page)
    while True:
        look.rewind(start)
        state = State.load()
        if not state.pairs:
            look.picture(state)
            try:
                add_channel(back="Not now", top=start)
            except look.Back:
                if not State.load().pairs:
                    raise
            continue
        action, _, name = look.home(state, leave).partition(" ")
        look.rewind(start)
        try:
            {"channel": channel_screen, "place": place_screen, "topic": new_topic, "new-channel": lambda _: add_channel(), "try": lambda _: try_routing()}[action](name)
        except look.Back:
            continue


# ---------- commands for scripts ----------


@click.group()
def post() -> None:
    """Channels, for scripts. These commands never ask. By hand, run `legion` and pick Channels."""


def the_place(state: State, address: str, topic: str | None) -> Place:
    if address not in state.pairs:
        stop(f"I don't know {address}. Open Channels on the start page.")
    if topic and not state.channel(address).topics:
        stop(f"{state.channel(address).name} has no topics. Leave --topic out.")
    return state.find(address, topic) or state.add(address, topic)


def known(guardian: str | None) -> None:
    guardians = Memory.load().guardians
    if guardian and guardian not in guardians:
        stop(f"I don't know the Guardian {guardian}. You have: {', '.join(guardians) or 'none yet'}")


@post.command()
@click.argument("channel", required=False, type=click.Choice(list(CHANNELS)))
def pair(channel: str | None) -> None:
    """Connect a channel."""
    stop("Pair in legion → Channels. Pairing requires the owner at the console.")


@post.command()
@click.argument("address")
@click.option("--topic")
@click.option("--for", "purpose", required=True, type=click.Choice(list(PURPOSES)))
@click.option("--guardian", "guardians", multiple=True)
@click.option("--repo", "repos", multiple=True, help=r"Absolute demo folder, such as X:\demo\shop.")
@click.option("--send", default="", help="What to send, in your own words. Empty means everything.")
def use(address: str, topic: str | None, purpose: str, guardians: list[str], repos: list[str], send: str) -> None:
    """Prepare what a channel or topic is used for. A person allows it in `legion`."""
    for name in guardians:
        known(name)
    if any(repo not in look.DEMO_REPOS for repo in repos):
        stop(r"Enter an absolute demo repository: X:\demo\shop or X:\demo\blog.")
    state = State.load()
    channel = state.channel(address) if address in state.pairs else stop(f"I don't know {address}. Open Channels on the start page.")
    if purpose == "talk" and (len(guardians) != 1 or len(repos) > 1 or send):
        stop("To talk, give one --guardian and at most one --repo.")
    if purpose == "mail" and (len(repos) != 1 or guardians or send):
        stop("To leave messages, give one --repo.")
    if not fits(purpose, channel):
        stop(f"{address} can only {'send messages to Legion' if channel.incoming else 'receive messages'}, so this purpose doesn't fit.")
    place = state.find(address, topic)
    if place and place.purpose == purpose and (
        (place.guardians and (not guardians or set(guardians) - set(place.guardians))) or
        (place.repos and (not repos or set(repos) - set(place.repos))) or (place.send and not send)
    ):
        stop("A script cannot make a topic wider. Change its filters in legion → Channels.")
    place = place or the_place(state, address, topic)
    new = state.with_send(Place(place.id, address, topic, purpose, list(guardians), list(repos), send=place.send, send_id=place.send_id, waiting=True), send)
    if new == state.prepared.get(place.id) or replace(new, waiting=False) == replace(place, waiting=False, orders=False):
        return look.show("skip: already done")
    state.prepared[place.id] = new
    state.save()
    click.echo("Prepared. A person must allow it: run legion, then Channels.")


@post.command()
@click.argument("address")
@click.argument("topic")
@click.argument("name")
def rename(address: str, topic: str, name: str) -> None:
    """Give a topic another name."""
    state = State.load()
    place = state.find(address, topic) or stop(f"There is no topic “{topic}” in {address}. Open Channels on the start page.")
    if state.find(address, name):
        stop(f"The topic “{name}” already exists.")
    state.replace(replace(place, topic=name))
    look.good(f"“{topic}” is now “{name}”.")


@post.command()
@click.argument("address")
@click.argument("topic")
def remove(address: str, topic: str) -> None:
    """Remove a topic from Legion."""
    state = State.load()
    place = state.find(address, topic) or stop(f"There is no topic “{topic}” in {address}. Open Channels on the start page.")
    state.end_orders(place)
    state.prepared.pop(place.id, None)
    state.places.remove(place)
    state.save()
    look.good(f"“{topic}” is removed.")


@post.command()
@click.argument("address")
def unpair(address: str) -> None:
    """Remove a channel, its key and everything set up in it."""
    do_unpair(address) if address in State.load().pairs else stop(f"I don't know {address}. Open Channels on the start page.")


@post.command()
@look.view_options
def status(as_json, no_color, width) -> None:
    """Show what each channel and topic is used for."""
    state = State.load()
    items = [{"name": address, "type": kind, "topics": [asdict(place) for place in state.of(address)]}
             for address, kind in state.pairs.items()]
    look.print_view(items, lambda _: look.channel_view(state), as_json, no_color, width)


@post.command("revoke-orders")
@click.argument("address")
@click.option("--topic")
def revoke_orders(address, topic) -> None:
    state = State.load()
    place = state.find(address, topic)
    if not place:
        stop("No such topic. Open Channels on the start page.")
    state.end_orders(place)
    state.save()
    click.echo("Orders are off.")
