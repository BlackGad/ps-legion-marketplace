"""Demo of the `legion` start screen. Nothing real is started."""
import sys
from pathlib import Path

import click
from rich.text import Text

import limits
import look
import post
from guardians import ask_guardian, forget_guardian, new_guardian, notes_page, remove_guardian, remove_duty, rename_guardian, write_duty
from sessions import ACCOUNTS, FILE, Account, Guardian, Memory, Session, account


def stop(text: str) -> None:
    raise click.ClickException(text)


def by_hand() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask_account(text: str, without: str | None = None) -> str:
    start = len(look.page)
    options = {item.name: f"{item.name}   {item.tool}, {f'{item.left}% left' if item.left else f'empty, renews {item.renews}'}{f', same subscription as {item.shares}' if item.shares else ''}" for item in ACCOUNTS if item.name != without}
    picked = None
    while True:
        picked = look.choose(text, options, picked, names="class:account")
        if account(picked).left:
            return picked
        look.rewind(start)
        look.bad(f"{picked} is empty. It renews {account(picked).renews}.")


def started(session: Session, how: str, knows: str) -> None:
    where: Account = account(session.account)
    duties = ", ".join(Memory.load().guardians[session.guardian].duties)
    look.box(
        f"[bold sky_blue1]{session.guardian}[/]  {duties}\n[bright_black]Session[/]   {session.id}{f', continues {session.came_from}' if session.came_from else ''}\n[bright_black]Account[/]   [dark_sea_green2]{where.name}[/], {where.left}% left\n[bright_black]Folder[/]    {session.folder}\n[bright_black]Knows[/]     {knows}\n\n[bright_black]The start hook tells it:[/] start overseer, session {session.id}",
        f"{where.tool} starts here: {how}",
        "green",
    )


def start_new() -> None:
    picked, start = {}, len(look.page)

    def guardian() -> None:
        picked["guardian"] = ask_guardian()

    def on_account() -> None:
        picked["account"] = ask_account(f"Which account should {picked['guardian']} use?")

    look.walk(guardian, on_account)
    look.rewind(start)
    memory = Memory.load()
    session = Session(memory.new_id(), picked["guardian"], picked["account"], str(Path.cwd()))
    memory.sessions.append(session)
    memory.save()
    started(session, "a new session", "its notes, its handoff and your notes")
    look.show()
    try:
        session.work = look.write("Pretend to work. What do you ask it to do?")
    except look.Back:
        return
    memory.save()


def carry_on(session: Session) -> None:
    """The usual case: same account, whole conversation."""
    start = len(look.page)
    where = account(session.account)
    if not where.left:
        look.bad(f"{where.name} is empty. It renews {where.renews}.")
        look.quiet("Another account can continue from the handoff, but it won't have the old conversation.")
        look.choose("What do you want to do?", {"move": "Continue on another account"})
        look.rewind(start)
        return move(session)
    session = use(session, session.account)
    started(session, "the same session", "the whole conversation and its handoff")
    look.pause("Press any key to leave the demo")


def move(session: Session, target: str | None = None) -> None:
    """The edge case: another account, from the handoff."""
    start = len(look.page)
    if not target:
        look.quiet("It continues from the handoff. The old conversation doesn't come along.")
        target = ask_account(f"Which account should continue “{session.work or 'no work yet'}”?", session.account)
        look.rewind(start)
    session = use(session, target)
    started(session, "a new session, from the handoff", "a copy of the handoff and notes, not the old conversation")
    look.pause("Press any key to leave the demo")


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
    look.box(f"[bold sky_blue1]{session.guardian}[/]  [bold]{session.work or 'no work yet'}[/]  [dark_sea_green2]{session.account}[/]  [bright_black]{session.id}[/]\n\nIt leaves this list, and {session.guardian} forgets where this work stopped.\nFiles and repositories are not touched.", "Delete this session?", "red")
    if look.yes("Delete it?", default=False):
        memory.remove(session_id)


LETTERS = {"r": rename, "p": pin, "x": delete}  # keys that work on a selected session


def guardians_screen() -> None:
    start, picked = len(look.page), None
    while True:
        look.rewind(start)
        guardians = Memory.load().guardians
        if not guardians:
            new_guardian()
            continue
        options = {f"= {name}": f"{name}   {', '.join(own.duties)}" for name, own in guardians.items()}
        answer = look.choose("Your Guardians", {**options, "new": "+ New Guardian"}, picked if picked in options else None, names="class:guardian", keys={"Enter": "open", "r": "rename", "x": "delete"})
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


def limits_screen() -> None:
    look.show(Text(limits.table(look.console.width)), no_wrap=True)
    look.pause("Press any key to go back")


def status_screen() -> None:
    memory = Memory.load()
    channels = post.State.load().pairs
    lines = [
        ("Service", "[green]running[/]"),
        ("Sessions", f"{len(memory.sessions)} in the list, 1 open now" if memory.sessions else "none yet"),
        ("Helpers", "2 working, 1 finished and waiting for a look"),
        ("Channels", ", ".join(f"[sandy_brown]{name}[/]" for name in channels) or "none yet"),
        ("Version", "0.54.0, up to date"),
    ]
    look.box("\n".join(f"[bright_black]{name:<11}[/]{text}" for name, text in lines), "Status")
    look.pause("Press any key to go back")


SCREENS = {"guardians": guardians_screen, "channels": lambda: post.menu("← Back"), "limits": limits_screen, "status": status_screen}


def places() -> dict[str, tuple[str, str, str]]:
    """What the main screen offers besides sessions: value -> name, note and the colour of the note."""
    quiet, attention = "class:instruction", "class:warning"
    empty = [item.name for item in ACCOUNTS if not item.left]
    return {
        "guardians": ("Guardians", ", ".join(Memory.load().guardians) or "none yet", quiet),
        "channels": ("Channels", ", ".join(post.State.load().pairs) or "none yet, connect Telegram here", quiet),
        "limits": ("Limits", f"{', '.join(empty)} is empty" if empty else "all accounts have room", attention if empty else quiet),
        "status": ("Status", "everything is running", quiet),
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
            sessions = memory.recent(True) if everything else memory.recent()[:8]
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
                return start_new()
            if answer == "move":
                return pick_and_move()
            return carry_on(memory.session(answer.removeprefix("= ")))
        except look.Back:
            continue


def row(session: Session) -> list[list]:
    empty = not account(session.account).left
    where = [("class:warning", f"{session.account}, empty")] if empty else [("class:account", session.account)]
    work = ("bold", session.work) if session.work else ("class:instruction", "no work yet")
    newer = Memory.load().continued_as(session.id)
    note = ("class:instruction", f"continued as {newer.id}") if newer else ("class:pointer", "★ pinned" if session.pinned else "")
    return [[("class:instruction", session.id)], [("class:guardian", session.guardian)], [work], where, [("class:instruction", session.ago)], [note]]


@click.group(invoke_without_command=True)
@click.option("--new", is_flag=True, help="Start a new session (with --guardian and --account).")
@click.option("--guardian")
@click.option("--account", "on")
@click.option("--continue", "session_id", metavar="ID", help="Continue a session. With --account: from the handoff on that account.")
@click.pass_context
def legion(context, new, guardian, on, session_id) -> None:
    """Start or continue a session. Without options it asks."""
    if context.invoked_subcommand:
        return
    memory = Memory.load()
    if on and not account(on):
        stop(f"I don't know the account {on}. You have: {', '.join(item.name for item in ACCOUNTS)}")
    if session_id:
        session = memory.session(session_id) or stop(f"There is no session {session_id}. See: legion list")
        target = on or session.account
        if not account(target).left:
            stop(f"{target} is empty. It renews {account(target).renews}. Add --account to continue from the handoff on another one.")
        moved = target != session.account
        session = use(session, target)
        return click.echo(f"{session.id}: {session.guardian} continues on {target}, " + ("from the handoff" if moved else "with the whole conversation"))
    if new:
        if guardian not in memory.guardians or not on:
            stop(f"Name both: --guardian ({', '.join(memory.guardians) or 'none yet, see: legion guardian'}) and --account")
        if not account(on).left:
            stop(f"{on} is empty. It renews {account(on).renews}.")
        session = Session(memory.new_id(), guardian, on, str(Path.cwd()))
        memory.sessions.append(session)
        memory.save()
        return click.echo(f"{session.id}: {guardian} starts on {on}")
    if not by_hand():
        stop("Without a person here, say what to do: --continue ID, or --new --guardian NAME --account NAME")
    look.open_screen()
    look.header("Legion")
    menu()


legion.add_command(post.post)


@legion.group()
def mcp() -> None:
    """Legion's tools for a chat, from a shell."""


@mcp.command()
@click.option("--guardian", help="Start a new session of this Guardian.")
@click.option("--session", "session_id", help="Continue this session.")
@click.option("--account", "on", help="The account this app is signed in to. In the demo: claude-a.")
def overseer(guardian, session_id, on) -> None:
    """What a chat calls when you say "start overseer". Without options it lists."""
    memory = Memory.load()
    if on and not account(on):
        stop(f"I don't know the account {on}")
    if guardian and session_id:
        stop("Name a Guardian or a session, not both")
    if session_id:
        old = memory.session(session_id) or stop(f"There is no session {session_id}")
        session = memory.go_on(old, on or old.account)
        how = "the same session" if session.id == old.id else f"a new session, with a copy of the handoff of {old.id}"
    elif guardian:
        if guardian not in memory.guardians:
            stop(f"I don't know the Guardian {guardian}. You have: {', '.join(memory.guardians) or 'none yet'}")
        session, how = Session(memory.new_id(), guardian, on or "claude-a", str(Path.cwd())), "a new session"
        memory.sessions.append(session)
        memory.save()
    else:
        click.echo("Guardians")
        for name, own in memory.guardians.items():
            click.echo(f"  {name}: {', '.join(own.duties)}")
        click.echo("Sessions")
        for item in memory.recent():
            click.echo(f"  {item.id}  {item.guardian}  {item.work or 'no work yet'}  {item.account}  {item.ago}")
        return click.echo("Ask the owner which one, then call again with --guardian or --session.")
    own = memory.guardians[session.guardian]
    click.echo(f"session: {session.id}   (name it in every later call)\n{how}\nYou are {session.guardian}.\nCharacter: {own.character or 'not set'}\nDuties: {', '.join(own.duties)}\nNotes: {' '.join(own.notes) or 'none yet'}")
    others = [f"{name} ({', '.join(other.duties)})" for name, other in memory.guardians.items() if name != session.guardian]
    click.echo(f"Other Guardians: {'; '.join(others) or 'none'}")


@legion.command("limits")
def limits_() -> None:
    """What each account has left."""
    click.echo(limits.table(look.console.width if sys.stdout.isatty() else None))


@legion.command("list")
def list_() -> None:
    """Recent sessions."""
    for item in Memory.load().recent():
        click.echo(f"{item.id}  {item.guardian}  {item.work or 'no work yet'}  {item.account}  {item.ago}{'  pinned' if item.pinned else ''}")


@legion.command()
@click.argument("name")
@click.option("--duty")
@click.option("--character")
@click.option("--note", help="Adds one note.")
def guardian(name, duty, character, note) -> None:
    """Create a Guardian, or add a duty or note to it, or change its character."""
    memory = Memory.load()
    if name not in memory.guardians and not duty:
        stop("A new Guardian needs --duty")
    own = memory.guardians.setdefault(name, Guardian([]))
    before = repr(own)
    if duty and duty not in own.duties:
        own.duties.append(duty)
    own.character = character or own.character
    if note and note not in own.notes:
        own.notes.append(note)
    memory.save()
    click.echo("skip: already so" if repr(own) == before else f"{name}: {', '.join(own.duties)}")


@legion.command("remove-guardian")
@click.argument("name")
def remove_guardian_(name) -> None:
    """Remove a Guardian with its notes, duties and sessions. Does not ask."""
    if name not in Memory.load().guardians:
        stop(f"I don't know the Guardian {name}")
    forget_guardian(name)
    click.echo(f"{name} is removed")


@legion.command()
@click.option("--many", is_flag=True, help="Twenty sessions.")
def sample(many) -> None:
    """Fill the demo with two Guardians and three sessions."""
    memory = Memory.sample()
    for number in range(17 if many else 0):
        old = memory.sessions[number % 3]
        memory.sessions.append(Session(memory.new_id(), old.guardian, old.account, old.folder, f"{Path(old.folder).name}: task {number + 1}", old.used - (number + 1) * 7200))
    memory.save()
    post.State.sample().save()
    click.echo(f"The demo now has two Guardians and {len(memory.sessions)} sessions.")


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
