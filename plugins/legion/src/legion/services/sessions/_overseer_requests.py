from pathlib import Path

from legion.core._home import check_guardian_id, resolve_directory, same_path
from legion.core._launch_record import REFUSAL, GuardianLaunch
from legion.core._plugin import packaged_skills
from legion.core._validate import problem_line
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_row import guardian_rows
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import CALL_ID_PATTERN, activity_text
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_row import recent_sessions, session_rows
from legion.services.sessions._session_store import SessionStore

OPEN = "Ask the owner which Guardian or short session ID to start here. Run `legion` to open it from the console."
FIRST = "Ask the owner for a name and one duty. Start the first Guardian with `overseer` using name and duty from their answer."


def check_overseer_launch(launch: GuardianLaunch, *, session_store: SessionStore) -> None:
    if not launch.open_chat and launch.call_id:
        try:
            record = session_store.read_session(launch.session_id)
        except ValueError:
            raise ValueError(REFUSAL) from None
        if record.guardian != launch.guardian or record.tool != launch.tool or record.account != launch.account or not same_path(record.folder, launch.repo):
            raise ValueError(REFUSAL)


def start_open_chat(
    folder: Path,
    tool: str,
    *,
    guardian: str | None = None,
    session: str | None = None,
    name: str | None = None,
    duty: str | None = None,
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> GuardianLaunch:
    if tool not in ("unknown", "shell") and tool not in packaged_skills():
        raise ValueError("Use a tool name from Legion's installed tools.")
    folder = resolve_directory(folder)
    if not folder.is_dir():
        raise ValueError("Choose an existing folder for this chat.")
    if (name is None) != (duty is None) or sum(value is not None for value in (guardian, session, name)) != 1:
        raise ValueError("Choose one Guardian, one short session ID, or a name and duty for the first Guardian.")

    if name is not None and duty is not None:
        if CALL_ID_PATTERN.search(name) or CALL_ID_PATTERN.search(duty):
            raise ValueError("Keep call IDs out of Guardian names and duties.")
        listing = guardian_store.list_guardians()
        if listing.guardians or listing.problems:
            raise ValueError("The first Guardian already exists or needs repair. Call `overseer({})` to see Guardians.")
        guardian = guardian_store.new_guardian_id(name)
        guardian_store.create_guardian(Guardian(guardian, name, [duty]), f"# {name}\n")

    if session is not None:
        if session_store.session_removed(session):
            raise SessionRemovedError(session)
        source = session_store.read_session(session)
        guardian_store.require_identity(source.guardian)
        record = session_store.copy_session(session, tool, "", folder=folder, open_chat=True)
    else:
        assert guardian is not None
        advice = "Use the ID in brackets from `overseer({})`."
        if CALL_ID_PATTERN.search(guardian):
            raise ValueError(advice)
        try:
            check_guardian_id(guardian)
        except ValueError as error:
            raise ValueError(f"{error}. {advice}") from None
        guardian_store.require_identity(guardian)
        record = session_store.create_session(guardian, tool, "", folder, open_chat=True)
    return open_chat_launch(record)


def overseer_list(home: Path, *, guardian_store: GuardianStore, session_store: SessionStore) -> str:
    problems: list[str] = []
    rows = recent_sessions(session_rows(problems.append, guardian_store=guardian_store, session_store=session_store))
    sessions = [f"- {row.id} · {row.guardian_name} · {row.title or 'no work yet'} · {activity_text(row.last_activity)}" for row in rows[:5]]
    try:
        guardians = [
            f"- {problem_line(row.problem)}" if row.problem else f"- {row.name} ({row.id}) · {', '.join(row.duties)}"
            for row in guardian_rows(home, guardian_store=guardian_store, session_store=session_store)
        ]
    except ValueError as error:
        guardians = [f"- {error}"]
    lines = ["Recent sessions", *(sessions or ["- None"]), "", "Guardians", *(guardians or ["- None"])]
    if problems:
        lines.extend(["", "Problems", *(f"- {problem}" for problem in problems)])
    return "\n".join([*lines, "", OPEN if guardians else FIRST])


def overseer_title(launch: GuardianLaunch, title: str, *, session_store: SessionStore) -> str:
    renamed = session_store.rename_session(launch.session_id, title, by_owner=False)
    return f'Session title set to "{title}".' if renamed else f'Session title is already "{title}".'
