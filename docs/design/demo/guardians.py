"""Guardians and their duties: the questions and pages, the same everywhere in the demo."""
import look
from rich.markup import escape
from rich.text import Text

from sessions import Guardian, Memory
from state import State

DUTY_HINT = "In your words, like: developer, reviewer, developing random stuff."


def unique(taken, current: str = ""):
    def check(value: str):
        value = value.strip()
        return "Give it a name." if not value else "This name is already used." if value != current and value in taken else True

    return check


def ask_guardian(text: str = "Which Guardian?", current: str | None = None) -> str:
    guardians = Memory.load().guardians
    if not guardians:
        look.quiet("A Guardian is your assistant with a name. It remembers its work and what you teach it.")
        return new_guardian()
    start = len(look.page)
    while True:
        look.rewind(start)
        answer = look.choose(text, {**{f"= {name}": f"{name}   {', '.join(own.duties)}" for name, own in guardians.items()}, "new": "+ New Guardian"}, f"= {current}" if current in guardians else None, names="class:guardian")
        if answer != "new":
            return answer.removeprefix("= ")
        look.rewind(start)
        try:
            return new_guardian()
        except look.Back:
            continue


def new_guardian() -> str:
    memory, answers = Memory.load(), {}

    def name() -> None:
        answers["name"] = look.write("Name of the new Guardian:", answers.get("name", ""), unique(memory.guardians))

    def duty() -> None:
        look.quiet(f"{DUTY_HINT} More duties can be added later.")
        answers["duty"] = look.write(f"What is the duty of {answers['name']}?", answers.get("duty", ""), unique([]))

    look.walk(name, duty)
    memory.guardians[answers["name"]] = Guardian([answers["duty"]])
    memory.save()
    return answers["name"]


def rename_guardian(name: str) -> str:
    memory = Memory.load()
    new = look.write("New name of the Guardian:", name, unique(memory.guardians, name))
    memory.guardians = {new if key == name else key: own for key, own in memory.guardians.items()}
    for session in memory.sessions:
        session.guardian = new if session.guardian == name else session.guardian
    memory.save()
    state = State.load()
    for place in state.places:
        place.guardians = [new if item == name else item for item in place.guardians]
    for letter in state.letters:
        if letter.guardian == name:
            letter.guardian = new
    state.save()
    return new


def remove_guardian(name: str) -> bool:
    memory, state = Memory.load(), State.load()
    sessions = [item for item in memory.sessions if item.guardian == name]
    places = [place for place in state.places if name in place.guardians]
    lines = [f"[bold sky_blue1]{name}[/] is removed with its character, notes, duties and handoff.", f"Sessions that leave the list: {len(sessions)}", f"Channels and topics it no longer reaches: {len(places)}", "", "Repositories are not touched. This can't be undone."]
    look.box("\n".join(lines), "Remove this Guardian?", "red")
    if not look.yes(f"Remove {name}?", default=False):
        return False
    forget_guardian(name)
    return True


def forget_guardian(name: str) -> None:
    memory, state = Memory.load(), State.load()
    sessions = [item for item in memory.sessions if item.guardian == name]
    del memory.guardians[name]
    memory.sessions = [item for item in memory.sessions if item.guardian != name]
    memory.save()
    for place in [place for place in state.places if name in place.guardians]:
        place.guardians.remove(name)
        if not place.guardians:  # an empty list would mean "any Guardian"
            state.end_orders(place)
            place.purpose, place.repos, place.send, place.send_id = None, [], "", ""
            place.revision += 1
    for letter in state.unfinished():
        if letter.taken in {item.id for item in sessions}:
            letter.taken = ""
    state.save()


# ---------- duties ----------


def write_duty(name: str, duty: str = "") -> str:
    """Add a duty, or change the text of the given one."""
    memory = Memory.load()
    duties = memory.guardians[name].duties
    look.quiet(DUTY_HINT)
    new = look.write(f"Duty of {name}:", duty, unique(duties, duty))
    if duty:
        duties[duties.index(duty)] = new
    else:
        duties.append(new)
    memory.save()
    return new


def remove_duty(name: str, duty: str) -> bool:
    memory = Memory.load()
    duties = memory.guardians[name].duties
    if len(duties) == 1:
        look.bad("A Guardian needs at least one duty. Change this one instead.")
        look.pause("Press any key to go back")
        return False
    if not look.yes(f"Remove the duty {duty} from {name}?", default=False):
        return False
    duties.remove(duty)
    memory.save()
    return True


# ---------- notes ----------


def notes_page(name: str) -> None:
    start, selected = len(look.page), None
    keys = {"Enter": "change", "x": "delete"}
    while True:
        look.rewind(start)
        memory = Memory.load()
        notes = memory.guardians[name].notes
        options = {f"= {number}": note for number, note in enumerate(notes)}
        answer = look.choose(f"Notes of {name}: what it should always remember", {**options, "new": "+ New note"}, selected if selected in options else None, names="", keys=keys)
        look.rewind(start)
        kind, _, rest = answer.partition(" ")
        selected = answer
        try:
            if kind == "new":
                notes.append(" ".join(look.write("New note:", check=lambda value: bool(value.strip()) or "Write the note.").split()))
                selected = f"= {len(notes) - 1}"
            elif kind == "x":
                selected, number = rest, int(rest.removeprefix("= "))
                look.show(f"“{notes[number]}”\n", markup=False)
                if look.yes("Delete this note?", default=False):
                    del notes[number]
                    selected = f"= {min(number, len(notes) - 1)}"
            else:
                notes[int(rest)] = look.write("Note:", notes[int(rest)], lambda value: bool(value.strip()) or "Write the note, or delete it with x.")
        except look.Back:
            continue
        memory.save()

def compact_notes(name: str) -> None:
    memory = Memory.load()
    notes = memory.guardians[name].notes.copy()
    if len(" ".join(notes)) < max(180, memory.compaction_declined.get(name, 0) + 120):
        return
    seen, removed = [], []
    for note in notes:
        if note.casefold() in [line.casefold() for line in seen]:
            removed.append((note, "This rule is already in the notes."))
        else:
            seen.append(note)
    if not removed:
        return
    look.box(Text("\n".join(f"• {look.clean(note)}\n  {reason}" for note, reason in removed)), f"Compact {escape(name)}’s notes")
    yes = look.yes("Replace the notes with the shorter copy?", default=False)
    memory = Memory.load()
    if memory.guardians[name].notes != notes:
        look.bad("The notes changed while you were reading. Nothing was replaced.")
    elif yes:
        memory.note_backups[name] = notes
        memory.guardians[name].notes = seen
        memory.save()
        look.good("Shorter notes saved. The previous copy is kept.")
    else:
        memory.compaction_declined[name] = len(" ".join(notes))
        memory.save()
        look.quiet("Kept the current notes.")
