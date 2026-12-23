"""Demo of the `legion` start screen. Nothing real is started."""
import os
import sys
from dataclasses import asdict

import click
from rich.markup import escape
from rich.text import Text

import limits
import look
import post
from guardians import ask_guardian, compact_notes, new_guardian, notes_page, remove_guardian, remove_duty, rename_guardian, write_duty
from sessions import ACCOUNTS, FILE, Memory, Session, account


def stop(text: str) -> None:
    raise click.ClickException(text)


def by_hand() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask_account(text: str, without: str | None = None) -> str:
    start = len(look.page)
    if not Memory.load().accounts_ready:
        look.quiet("No accounts yet. Run legion account add to see the tools.")
        look.pause("Press any key to go back")
        raise look.Back
    options = {item.name: f"{item.name}   {item.tool}, {f'{item.left}% left' if item.left else f'empty, renews {item.renews}'}{f', same subscription as {item.shares}' if item.shares else ''}" for item in ACCOUNTS if item.name != without}
    picked = None
    while True:
        picked = look.choose(text, options, picked, names="class:account")
        if account(picked).left:
            return picked
        look.rewind(start)
        look.bad(f"{picked} is empty. It renews {account(picked).renews}.")


def started(session: Session, how: str, knows: str) -> None:
    where = account(session.account)
    duties = ", ".join(Memory.load().guardians[session.guardian].duties)
    look.box(
        f"[bold sky_blue1]{escape(look.clean(session.guardian))}[/]  {escape(look.clean(duties))}\n[bright_black]Session[/]   {session.id}{f', continues {session.came_from}' if session.came_from else ''}\n[bright_black]Account[/]   [dark_sea_green2]{where.name}[/], {where.left}% left\n[bright_black]Folder[/]    {session.folder}\n[bright_black]Knows[/]     {knows}",
        f"{where.tool} starts here: {how}",
        "green",
    )


def start_new() -> None:
    picked, start = {}, len(look.page)

    def guardian() -> None:
        picked["guardian"] = ask_guardian()

    def on_account() -> None:
        if not Memory.load().accounts_ready:
            look.quiet("No accounts yet. Run legion account add to see the tools.")
            look.pause("Press any key to go back")
            return
        picked["account"] = ask_account(f"Which account should {picked['guardian']} use?")

    look.walk(guardian, on_account)
    if "account" not in picked:
        return
    look.rewind(start)
    memory = Memory.load()
    session = Session(memory.new_id(), picked["guardian"], picked["account"], "shop")
    memory.go_on(session, session.account)
    started(session, "a new session", "its notes, its handoff and your notes")
    chat_screen(session)


def carry_on(session: Session) -> None:
    """The usual case: same account, whole conversation."""
    start = len(look.page)
    where = account(session.account)
    if session.running or not session.history or not where or not where.left:
        reason = "The session is still open." if session.running else "The conversation is gone." if not session.history else (
            f"{where.name} is empty. It renews {where.renews}." if where else "This account is no longer available.")
        look.bad(reason)
        look.quiet("Another account can continue from the handoff, but it won't have the old conversation.")
        look.choose("What do you want to do?", {"move": "Continue on another account"})
        look.rewind(start)
        return move(session)
    session = use(session, session.account)
    started(session, "the same session", "the whole conversation and its handoff")
    chat_screen(session)


def move(session: Session, target: str | None = None) -> None:
    """The edge case: another account, from the handoff."""
    start = len(look.page)
    if not target:
        look.quiet("It continues from the handoff. The old conversation doesn't come along.")
        target = ask_account(f"Which account should continue “{session.work or 'no work yet'}”?", session.account)
        look.rewind(start)
    session = use(session, target)
    started(session, "a new session, from the handoff", "a copy of the handoff and notes, not the old conversation")
    chat_screen(session)


def use(session: Session, name: str) -> Session:
    memory = Memory.load()
    return memory.go_on(memory.session(session.id), name)


def pick_and_move() -> None:
    sessions = {item.id: item for item in Memory.load().recent()}
    picked, start = {}, len(look.page)

    def which() -> None:
        picked["id"] = look.choose("Which session should continue on another account?", {item.id: f"{item.guardian}   {item.id}, {item.work or 'no work yet'}, on {item.account}" for item in sessions.values()}, picked.get("id"), names="class:guardian")

    look.walk(which, lambda: (look.rewind(start), move(sessions[picked["id"]]))[1])


def rename(session_id: str) -> None:
    memory = Memory.load()
    session = memory.session(session_id)
    session.work = look.write("New name of the session:", session.work, lambda value: bool(value.strip()) or "Give it a name.")
    memory.save()


def pin(session_id: str) -> None:
    memory = Memory.load()
    session = memory.session(session_id)
    session.pinned = not session.pinned
    memory.save()


def delete(session_id: str) -> None:
    memory = Memory.load()
    session = memory.session(session_id)
    if session.running:
        look.bad("This session is still open. Close its tool before deleting it.")
        look.pause("Press any key to go back")
        return
    look.box(f"[bold sky_blue1]{escape(look.clean(session.guardian))}[/]  [bold]{escape(look.clean(session.work or 'no work yet'))}[/]  [dark_sea_green2]{session.account}[/]  [bright_black]{session.id}[/]\n\nIt leaves this list, and {escape(look.clean(session.guardian))} forgets where this work stopped.\nFiles and repositories are not touched.", "Delete this session?", "red")
    if look.yes("Delete it?", default=False):
        memory.remove(session_id)
        state = post.State.load()
        for letter in state.unfinished():
            if letter.taken == session_id:
                letter.taken = ''
        state.save()


LETTERS = {"r": rename, "p": pin, "x": delete}  # keys that work on a selected session


def guardians_screen() -> None:
    start, picked = len(look.page), None
    while True:
        look.rewind(start)
        guardians = Memory.load().guardians
        if not guardians:
            new_guardian()
            continue
        menu = guardian_view(guardian_data(Memory.load()))
        for name in guardians:
            menu.row_keys(f"= {name}", {"Enter": "open", "r": "rename", "x": "delete"})
        menu.lines.append([])
        menu.row("new", [("class:add", "+ New Guardian")])
        menu.lines.append([])
        menu.row("back", [("class:command", "← Back")])
        if picked in menu.values.values():
            menu.at = list(menu.values.values()).index(picked)
        answer = look._answer(menu)
        if answer == "back":
            raise look.Back
        look.rewind(start)
        kind, _, rest = answer.partition(" ")
        name = rest.removeprefix("= ")
        picked = f"= {name}"
        try:
            if kind == "new":
                picked = f"= {new_guardian()}"
            elif kind == "r":
                picked = f"= {rename_guardian(name)}"
            elif kind == "x":
                remove_guardian(name)
            else:
                guardian_screen(name)
        except look.Back:
            continue


def about(name: str) -> dict[str, list]:
    own = Memory.load().guardians[name]
    count = len(own.notes)
    return {"name": look.setting("Name", name), "character": look.setting("Character", own.character), "notes": look.setting("Notes", f"{count} note{'' if count == 1 else 's'}" if count else "", "none yet")}


def guardian_screen(name: str) -> None:
    start, selected = len(look.page), None
    while True:
        look.rewind(start)
        memory = Memory.load()
        own = memory.guardians[name]
        answer = look.guardian_home(name, about(name), own.duties, selected)
        look.rewind(start)
        letter = answer[0] if answer[1:2] == " " else ""
        selected = answer[2:] if letter else answer
        kind, _, duty = selected.partition(" ")
        try:
            if letter == "x":
                remove_duty(name, duty)
            elif kind == "duty":
                selected = f"duty {write_duty(name, duty)}"
            elif kind == "add-duty":
                write_duty(name)
            elif kind == "name":
                name = rename_guardian(name)
            elif kind == "character":
                look.quiet("How it speaks and behaves, in your words. For example: calm and brief, shows the worst first.")
                own.character = look.write(f"Character of {name}:", own.character)
                memory.save()
            elif kind == "notes":
                notes_page(name)
            elif remove_guardian(name):
                return
        except look.Back:
            continue



def inbox_data(state: post.State) -> list[dict]:
    memory = Memory.load()
    return [
        {**asdict(letter), "address": letter.address,
         "missing": "Guardian gone" if letter.guardian and letter.guardian not in memory.guardians
         else "Folder gone" if letter.repo and letter.repo not in ("shop", "blog") else ""}
        for letter in state.unfinished()
    ]


def inbox_view(data, width=None) -> look.TableMenu:
    menu = look.TableMenu()
    menu.table("Inbox, unfinished letters", ["ID", "Address", "Sender", "Age", "Session", "Problem"], {
        item["id"]: [[("", item[key] or ("waiting" if key == "taken" else ""))]
                     for key in ("id", "address", "sender", "age", "taken", "missing")]
        for item in data
    }, width)
    if not data:
        menu.lines[-1] = [("class:instruction", "     No unfinished letters. Open Channels to try sending one.")]
    return menu


def inbox_screen() -> None:
    start, selected = len(look.page), ""
    while True:
        look.rewind(start)
        state = post.State.load()
        menu = inbox_view(inbox_data(state))
        menu.lines.append([])
        menu.row("back", [("class:command", "← Back")])
        if selected in menu.values.values():
            menu.at = list(menu.values.values()).index(selected)
        selected = look._answer(menu)
        if selected == "back":
            return
        letter = next(item for item in state.unfinished() if item.id == selected)
        try:
            letter_screen(state, letter)
        except look.Back:
            continue


def letter_screen(state, letter) -> None:
    related = state.linked(letter)
    transcript = []
    for item in related:
        transcript += [f"{item.id} · {item.address} · {item.level} · {item.taken or 'waiting'}",
                       *(item.conversation or [f"{item.sender}: {item.text}"]), ""]
    look.box(Text("\n".join(look.clean(line) for line in transcript).rstrip()), f"Conversation {letter.id}")
    action = look.choose("Letter", {"give": "Give to a Guardian", "remove": "! Remove this letter"})
    if action == "remove":
        if look.yes(f"Remove letter {letter.id} to {letter.address} from {letter.sender}?", default=False):
            letter.handled = True
            state.save()
        return
    guardians = Memory.load().guardians
    if not guardians:
        look.pause("Create a Guardian first. Press any key to go back")
        return
    target = look.choose("Give to which Guardian?", {name: name for name in guardians}, names="class:guardian")
    names = "; ".join(f"{item.id} to {item.address}" for item in related)
    source = state.place(letter.source)
    topic = f" from {source.address} / {source.topic or 'all messages'}" if source else ""
    look.quiet("The letters wait for the chosen Guardian. A letter moved to a different Guardian becomes information and loses its way back.")
    if look.yes(f"Give {names}{topic} to {target}?", default=False):
        state.give(related, target)


def chat_screen(session: Session | None = None) -> None:
    start = len(look.page)
    say = "Say something:"
    while True:
        look.rewind(start)
        if session:
            memory = Memory.load()
            session = memory.session(session.id)
            name = session.guardian
            look.show(Text(look.clean(f"{name} · session {session.id} · {session.work or 'no title yet'}")))
            if not session.conversation:
                look.quiet("Try “read shop”, “fix login in shop”, “check mail in blog”, or “rename session checkout”.")
            for line in session.conversation[-8:]:
                look.show(Text(look.clean(line)))
        else:
            look.quiet("An open chat. Say “start overseer” when you want a Guardian.")
        try:
            words = look.write(say)
        except look.Back:
            return
        if not words:
            continue
        if not session:
            if not (words == "start overseer" or words.startswith("start overseer ")):
                continue
            try:
                session = start_chat(words.removeprefix("start overseer").strip())
            except look.Back:
                pass
            continue
        session.conversation.append(f"owner: {words}")
        if words.startswith("start overseer"):
            session.conversation.append(f"{name}: This chat is attached to {name}. Open another chat for another Guardian.")
        elif words.startswith("rename session "):
            session.work = words.removeprefix("rename session ")
            session.conversation.append(f"{name}: Renamed this session to {session.work}.")
        elif words.startswith("remember "):
            memory.guardians[name].notes.append(" ".join(words.removeprefix("remember ").split()))
            memory.save()
            session.conversation.append(f"{name}: Saved in my Guardian notes.")
            memory.save()
            try:
                compact_notes(name)
            except look.Back:
                pass
            memory = Memory.load()
            session = memory.session(session.id)
        else:
            try:
                chat_work(memory, session, words)
            except look.Back:
                session.conversation.append(f"{name}: Left the work as it was.")
        memory.save()
        if words.startswith(("rename session ", "remember ", "read ", "check mail", "start overseer")):
            continue
        state = post.State.load()
        repo = demo_repo(words, session.folder)
        for topic in state.places:
            if topic.purpose == "talk" and topic.allows(name, fr"X:\demo\{repo}"):
                topic.last_writer = session.id
        state.save()


def start_chat(named: str) -> Session:
    memory = Memory.load()
    if not named:
        choices = {f"session {item.id}": f"{item.id}   {item.guardian} · {item.work or 'no title yet'}"
                   for item in memory.recent()}
        choices.update({f"guardian {name}": f"{name}   {', '.join(own.duties)}" for name, own in memory.guardians.items()})
        if not choices:
            named = new_guardian()
            memory = Memory.load()
        else:
            named = look.choose("Which Guardian or session?", choices).split(" ", 1)[1]
    old = memory.session(named)
    if old:
        choice = look.choose("The conversation is in another chat", {
            "there": f"Open {old.guardian} · {old.id} on {old.account}",
            "here": "~ Continue here from the handoff",
        })
        if choice == "there":
            return memory.go_on(old, old.account)
        return memory.go_on(old, "claude-a", chat="open-chat", copy=True)
    if named not in memory.guardians:
        look.bad(f"There is no Guardian or session named {escape(named)}.")
        look.pause("Press any key to go back")
        raise look.Back
    session = Session(memory.new_id(), named, "claude-a", "shop")
    session.conversation.append(f"{named}: Ready. This app cannot wake me when mail arrives.")
    return memory.go_on(session, session.account, chat="open-chat")


def demo_repo(words: str, default: str) -> str:
    return next((repo for repo in ("shop", "blog") if repo in words.lower().split()), default)


def chat_work(memory: Memory, session: Session, words: str) -> None:
    name = session.guardian
    repo = demo_repo(words, session.folder)
    state = post.State.load()
    if words.startswith("read "):
        count = sum(letter.repo == repo and not letter.guardian for letter in state.unfinished())
        session.conversation.append(f"{name}: Read {repo}. {count} letters in its repository mailbox.")
        return
    if words.startswith("check mail"):
        chat_mail(memory, session, state, repo, words.startswith("check mail in "))
        return
    if repo not in memory.sealed and repo not in session.declined:
        session.handoff = words
        memory.save()
        if look.yes(f"{repo} has no .legion yet. Should I create it first?", default=False):
            memory.sealed.append(repo)
            session.conversation.append(f"{name}: Created .legion for {repo} in the demo. Read what {repo} adds to my context.")
        else:
            session.declined.append(repo)
            session.conversation.append(f"{name}: I’ll work without {repo}’s project memory.")
    reviewers = [other for other, own in memory.guardians.items()
                 if other != name and "reviewer" in own.duties]
    if words.lower().startswith("review ") and "reviewer" not in memory.guardians[name].duties and reviewers:
        session.handoff = words
        memory.save()
        target = reviewers[0] if len(reviewers) == 1 else look.choose("Which reviewer?", {item: item for item in reviewers})
        if look.yes(f"{target} is a reviewer. Should I delegate “{words}” to {target}?", default=False):
            state.letters.append(post.Letter(state.new_id(), words, name, target, repo, reply_session=session.id))
            state.save()
            session.conversation.append(f"{name}: Sent an information letter to {target}. It waits for that Guardian.")
            return
    if words.startswith("regular "):
        duty = words.removeprefix("regular ")
        if duty not in memory.guardians[name].duties and look.yes(f"Add “{duty}” as a duty for {name}?", default=False):
            memory.guardians[name].duties.append(duty)
    session.work = session.work or words
    session.handoff = f"Finished: {words}"
    session.conversation.append(f"{name}: Finished “{words}”. Saved my handoff.")


def chat_mail(memory, session, state, repo, repository_only=False) -> None:
    name = session.guardian
    pending = state.unfinished()
    waiting_for_result = {item.first for item in pending if item.first}
    available = [letter for letter in pending if letter.taken in ("", session.id)
                 and ((not repository_only and letter.guardian == name) or (not letter.guardian and letter.repo == repo and name not in letter.passed))
                 and letter.id not in waiting_for_result]
    if not available:
        session.conversation.append(f"{name}: No waiting letters for me here.")
        return
    letter = available[0]
    session.conversation.append(f"{name}: {letter.sender} wrote “{letter.text}”")
    letter.taken = session.id
    fits = letter.guardian or ("editor" in memory.guardians[name].duties and letter.text.startswith("Proofread"))
    if not fits and letter.asked:
        letter.taken = ""
        letter.passed.append(name)
        state.save()
        session.conversation.append(f"{name}: The owner was already asked. I left the letter waiting.")
        return
    if not fits:
        letter.asked = True
        session.handoff = f"Asked about letter {letter.id}"
        memory.save()
        state.save()
        try:
            action = look.choose(f"{repo}: {letter.text} What should {name} do?", {
                "delegate": "Delegate", "once": "Do it this once", "duty": "Do it, and add the duty",
                "back to mail": "~ Put it back",
            })
            if action == "delegate":
                others = [item for item in memory.guardians if item != name]
                target = look.choose("Delegate to whom?", {item: item for item in others}) if others else ""
                if target and look.yes(f"Delegate letter {letter.id} to {target}?", default=False):
                    state.letters.append(post.Letter(state.new_id(), letter.text, name, target, repo, first=letter.id))
                    letter.conversation.append(f"{name}: Sent the work to {target}.")
                    state.save()
                    session.conversation.append(f"{name}: Waiting for {target}’s result.")
                    return
                action = "back to mail"
            if action == "duty":
                duty = look.write("Duty to add:", check=lambda value: bool(value.strip()) or "Name the duty.")
                if duty not in memory.guardians[name].duties:
                    memory.guardians[name].duties.append(duty)
        except look.Back:
            action = "back to mail"
        if action == "back to mail":
            letter.taken = ""
            letter.passed.append(name)
            letter.conversation.append(f"{name}: Put it back. The owner was asked because the duty did not fit.")
            state.save()
            session.conversation.append(f"{name}: Put the letter back in {repo}’s mailbox.")
            return
    if letter.first and letter.result:
        first = next((item for item in pending if item.id == letter.first), None)
        if first:
            first.conversation.append(f"{name}: {letter.text}")
            first.handled = True
            topic = state.place(first.source)
            if topic and topic.revision == first.source_revision:
                session.conversation.append(f"{name}: Answered through {topic.address} before settling the first letter.")
            else:
                session.conversation.append(f"{name}: The first letter has no way back. Here is the result.")
    elif letter.first:
        first = next((item for item in state.unfinished() if item.id == letter.first), None)
        if first:
            state.letters.append(post.Letter(state.new_id(), f"Result: {letter.text}", name, first.guardian,
                                             first.repo, first.taken, first=first.id, result=True))
    elif letter.reply_session:
        caller = memory.session(letter.reply_session)
        if caller:
            state.letters.append(post.Letter(state.new_id(), f"Result: {letter.text}", name, caller.guardian,
                                             letter.repo, caller.id, result=True))
    letter.conversation.append(f"{name}: Work settled.")
    letter.handled = True
    state.save()
    session.handoff = f"Settled letter {letter.id}"
    session.conversation.append(f"{name}: Settled letter {letter.id}.")


def limits_screen() -> None:
    look.show(Text(limits.table(look.console.width)), no_wrap=True)
    look.pause("Press any key to go back")


def status_data() -> dict:
    state = post.State.load()
    return {"service": "running in the demo", "sessions": len(Memory.load().sessions),
            "channels": list(state.pairs), "failed_deliveries": sum(map(len, state.failed.values()))}


def status_view(data) -> look.TableMenu:
    menu = look.TableMenu()
    menu.title("Status")
    for name, value in data.items():
        menu.lines.append([("class:instruction", name.replace("_", " ").capitalize().ljust(20)),
                           ("", (", ".join(value) or "none yet") if isinstance(value, list) else str(value))])
    return menu


def status_screen() -> None:
    look.show(look.view_text(status_view(status_data()), look.console.width, not look.no_color))
    look.pause("Press any key to go back")

SCREENS = {"guardians": guardians_screen, "channels": lambda: post.menu("← Back"), "inbox": inbox_screen, "chat": chat_screen, "limits": limits_screen, "status": status_screen}


def places() -> dict[str, tuple[str, str, str]]:
    """What the main screen offers besides sessions: value -> name, note and the colour of the note."""
    quiet, attention = "class:instruction", "class:warning"
    empty = [item.name for item in ACCOUNTS if not item.left]
    return {
        "guardians": ("Guardians", ", ".join(Memory.load().guardians) or "none yet", quiet),
        "channels": ("Channels", ", ".join(post.State.load().pairs) or "none yet, connect Telegram here", quiet),
        "limits": ("Limits", f"{', '.join(empty)} is empty" if empty else "all accounts have room", attention if empty else quiet),
        "status": ("Status", "everything is running", quiet),
        "inbox": ("Inbox", f"{len(post.State.load().unfinished())} unfinished", quiet),
        "chat": ("Try a chat", "say “start overseer” in an open chat", quiet),
    }


def leave() -> bool:
    try:
        return look.yes("Leave Legion?")
    except look.Back:
        return False


def menu() -> None:
    start, selected, everything = len(look.page), None, False
    while True:
        look.rewind(start)
        memory = Memory.load()
        try:
            sessions = memory.recent(True) if everything else memory.recent()[:5]
            answer = look.start_home({f"= {item.id}": row(item) for item in sessions}, places(), selected, len(memory.sessions) - len(sessions))
        except look.Back:  # people press Esc many times to leave the menus, so the last one asks
            if leave():
                return
            continue
        look.rewind(start)
        if answer == "back":
            return
        try:
            letter, _, rest = answer.partition(" ")
            if letter in LETTERS:
                selected = rest
                LETTERS[letter](rest.removeprefix("= "))
                continue
            if answer == "all":
                selected, everything = next(f"= {item.id}" for item in memory.recent(True) if item not in sessions), True
                continue
            if answer in SCREENS:
                selected = answer
                SCREENS[answer]()
                continue
            if answer == "new":
                start_new()
                continue
            if answer == "move":
                pick_and_move()
                continue
            selected = answer
            carry_on(memory.session(answer.removeprefix("= ")))
        except look.Back:
            continue


def row(session: Session) -> list[list]:
    empty = not account(session.account) or not account(session.account).left
    where = [("class:warning", f"{session.account}, empty")] if empty else [("class:account", session.account)]
    work = ("bold", session.work) if session.work else ("class:instruction", "no work yet")
    newer = Memory.load().continued_as(session.id)
    note = ("class:instruction", f"continued as {newer.id}") if newer else ("class:pointer", "★ pinned" if session.pinned else "")
    return [[("class:instruction", session.id)], [("class:guardian", session.guardian)], [work], where, [("class:instruction", session.ago)], [note]]


@click.group(invoke_without_command=True)
@click.option("--no-color", is_flag=True)
@click.option("--new", is_flag=True, help="Start a new session (with --guardian and --account).")
@click.option("--guardian")
@click.option("--account", "on")
@click.option("--continue", "session_id", metavar="ID", help="Continue a session. With --account: from the handoff on that account.")
@click.pass_context
def legion(context, new, guardian, on, session_id, no_color) -> None:
    """Start or continue a session. Without options it asks."""
    look.no_color = no_color or 'NO_COLOR' in os.environ
    look.console.no_color = look.no_color
    if context.invoked_subcommand:
        return
    memory = Memory.load()
    if on and not account(on):
        stop(f"I don't know the account {on}. You have: {', '.join(item.name for item in ACCOUNTS)}")
    if session_id:
        session = memory.session(session_id) or stop(f"There is no session {session_id}. See: legion session list")
        target = on or session.account
        if not memory.accounts_ready or not account(target) or not account(target).left or (target == session.account and (session.running or not session.history)):
            stop(f"{target} is unavailable. Add --account to continue from the handoff on another one.")
        moved = target != session.account
        session = use(session, target)
        return click.echo(f"{session.id}: {session.guardian} continues on {target}, " + ("from the handoff" if moved else "with the whole conversation"))
    if new:
        if not memory.accounts_ready:
            stop("No accounts yet. Run legion account add to see the tools.")
        if guardian not in memory.guardians or not on:
            stop(f"Name both: --guardian ({', '.join(memory.guardians) or 'none yet, see: legion guardian'}) and --account")
        if not account(on).left:
            stop(f"{on} is empty. It renews {account(on).renews}.")
        session = Session(memory.new_id(), guardian, on, "shop")
        memory.go_on(session, on)
        return click.echo(f"{session.id}: {guardian} starts on {on}")
    if not by_hand():
        stop("Without a person here, say what to do: legion session list, or --new --guardian NAME --account NAME")
    look.open_screen()
    look.header("Legion")
    menu()


legion.add_command(post.post)


@legion.group()
def mcp() -> None:
    """Legion's tools for a chat, from a shell."""


@mcp.command()
@click.option("--guardian", help="Start a new session of this Guardian.")
@click.option("--session", "session_id", help="Continue by short ID, or attach with the call ID.")
@click.option("--account", "on", default="claude-a")
@click.option("--chat", default="", help="The app’s demo conversation ID, when available.")
@click.option("--title", help="Rename the calling session.")
@click.option("--handoff", help="Replace the calling session’s handoff.")
def overseer(guardian, session_id, on, chat, title, handoff) -> None:
    """The shell route to the tool a chat uses for “start overseer”."""
    memory = Memory.load()
    if not account(on) or (guardian and session_id):
        return mcp_error("Use a demo account and name at most one Guardian or session.")
    if session_id and "-" in session_id:
        session = memory.caller(session_id, chat)
        if not session:
            return mcp_error("This call ID is no longer valid for this chat. Say start overseer again.")
        if title is not None:
            session.work = title
        if handoff is not None:
            session.handoff = handoff
        memory.save()
    elif title is not None or handoff is not None:
        return mcp_error("Changing a title or handoff requires the calling session’s call ID.")
    elif session_id:
        old = memory.session(session_id)
        if not old:
            return mcp_error("There is no session with that short ID.")
        session = memory.go_on(old, on, chat, copy=not chat or chat != old.chat)
    elif guardian:
        if guardian not in memory.guardians:
            return mcp_error("There is no Guardian with that name.")
        session = memory.go_on(Session(memory.new_id(), guardian, on, "shop"), on, chat)
    else:
        return look.answer({"guardians": guardian_data(memory), "sessions": session_data(memory.recent())})
    look.answer({
        "session": {**session_data([session])[0], "call_id": session.call_id},
        "context": {**asdict(memory.guardians[session.guardian]), "handoff": session.handoff,
                    "guardians": guardian_data(memory)},
        "limits": ["This app cannot wake a waiting chat."],
    })


def mcp_error(message: str) -> None:
    look.answer(None, {"code": "failed", "message": message})
    raise click.exceptions.Exit(1)


def session_data(sessions) -> list[dict]:
    return [{"id": item.id, "guardian": item.guardian, "title": item.work, "account": item.account,
             "last_used": item.used, "pinned": item.pinned, "came_from": item.came_from} for item in sessions]


def guardian_data(memory) -> list[dict]:
    return [{"name": name, "duties": own.duties} for name, own in memory.guardians.items()]


def guardian_view(data, width=None) -> look.TableMenu:
    menu = look.TableMenu()
    menu.table("Guardians", ["Name", "Duties"], {
        f"= {item['name']}": [[("class:guardian", item["name"])], [("", ", ".join(item["duties"]))]]
        for item in data
    }, width)
    return menu


@legion.command("limits")
@look.view_options
def limits_(as_json, no_color, width) -> None:
    """What each account has left."""
    look.print_view(limits.data(), lambda columns: limits.table(columns, narrow_blocks=True), as_json, no_color, width)


@legion.command("status")
@look.view_options
def status_(as_json, no_color, width) -> None:
    data = status_data()
    look.print_view(data, lambda _: status_view(data), as_json, no_color, width)


@legion.group("session")
def session_commands() -> None:
    """List and rename demo sessions."""


@session_commands.command("list")
@look.view_options
def session_list(as_json, no_color, width) -> None:
    items = Memory.load().recent(True)

    def draw(columns):
        menu = look.TableMenu()
        menu.table("Sessions", look.SESSION_HEADINGS, {item.id: row(item) for item in items}, columns)
        return menu

    look.print_view(session_data(items), draw, as_json, no_color, width)


@session_commands.command("rename")
@click.argument("session_id")
@click.argument("title")
def session_rename(session_id, title) -> None:
    memory = Memory.load()
    session = memory.session(session_id)
    if not session or not title.strip():
        stop("Give an existing short ID and a title. See legion session list.")
    session.work = title.strip()
    memory.save()
    click.echo(f"Renamed session {session_id}.")


@legion.group("guardian")
def guardian_commands() -> None:
    """Show demo Guardians."""


@guardian_commands.command("list")
@look.view_options
def guardian_list(as_json, no_color, width) -> None:
    data = guardian_data(Memory.load())
    look.print_view(data, lambda columns: guardian_view(data, columns), as_json, no_color, width)


@legion.group("inbox")
def inbox_commands() -> None:
    """Show unfinished demo letters."""


@inbox_commands.command("list")
@look.view_options
def inbox_list(as_json, no_color, width) -> None:
    data = inbox_data(post.State.load())
    look.print_view(data, lambda columns: inbox_view(data, columns), as_json, no_color, width)


@legion.group("channel")
def channel_commands() -> None:
    """Show demo channels."""


channel_commands.add_command(post.status, "list")


@legion.command()
@click.option("--many", is_flag=True, help="Twenty sessions.")
@click.option("--no-accounts", is_flag=True, help="Show the account setup hint when starting.")
def sample(many, no_accounts) -> None:
    """Fill the demo with three Guardians and seven sessions."""
    memory = Memory.sample()
    memory.accounts_ready = not no_accounts
    for number in range(17 if many else 4):
        old = memory.sessions[number % 3]
        memory.sessions.append(Session(memory.new_id(), old.guardian, old.account, old.folder, f"{old.folder}: task {number + 1}", old.used - (number + 1) * 7200))
    memory.save()
    post.State.sample().save()
    click.echo(f"The demo now has three Guardians and {len(memory.sessions)} sessions.")


@legion.command()
def reset() -> None:
    """Clear the demo, like on a new computer."""
    FILE.unlink(missing_ok=True)
    post.FILE.unlink(missing_ok=True)
    click.echo("The demo is empty again.")


def main() -> None:
    try:
        legion(prog_name="legion")
    except (look.Back, look.Cancelled):
        pass
    finally:
        look.close_screen()


if __name__ == "__main__":
    main()
