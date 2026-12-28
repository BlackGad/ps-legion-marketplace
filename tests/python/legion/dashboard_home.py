# Small invented homes for the dashboard: Guardians, sessions, projects and runs.
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import psutil
from launch_fakes import seed_guardian, write_guardian_registration
from legion.core._home import dispatch_journal
from legion.core._launch_record import GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.services.dispatch import _journal
from legion.services.guardians._guardian import Guardian
from legion.services.post.letters import InboxListing, InboxRow, Mailbox
from legion.services.repository._project_list import ProjectList
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import Session
from legion.services.stores import Stores
from strategy_fixtures import item, write_json

GOAL = "20260501-100000-a001"
MILESTONE = "20260501-100100-b001"


@dataclass
class DashboardHome:
    root: Path
    letters: list[InboxRow] = field(default_factory=list)

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def stores(self) -> Stores:
        return Stores(self.home)

    def inbox(self) -> InboxListing:
        return InboxListing(letters=self.letters)

    def guardian(self, name: str) -> None:
        seed_guardian(self.home, name.lower(), f"# {name}\n")
        self.stores.guardians.save_guardian(Guardian(name.lower(), name, ["developer"]))

    def project(self, name: str, goal: str = "", milestone: str = "", *, listed: bool = True) -> Path:
        path = (self.root / name).resolve()
        folder = path / ".legion/state/goals" / GOAL
        path.joinpath(".legion").mkdir(parents=True)
        if goal:
            write_json(folder / "goal.json", item(GOAL, goal, "active"))
        if milestone:
            write_json(folder / "milestones" / MILESTONE / "milestone.json", item(MILESTONE, milestone, "active", goalId=GOAL))
        if listed:
            ProjectList(self.home).add(path)
        return path

    def chat(self, guardian: str, title: str, *projects: Path, minutes: float = 0, session: Session | None = None) -> Session:
        # A conversation in an open chat. A given session gets one more conversation.
        store = self.stores.sessions
        if session is None:
            session = store.create_session(guardian, "claude", "claude-a", self.root, open_chat=True)
            store.rename_session(session.id, title)
        else:
            store.create_conversation(session.id, "claude", "claude-a", self.root, open_chat=True)
        session = store.read(session.id)
        newest = max(session.conversations, key=lambda conversation: conversation.created)
        self.read_places(open_chat_launch(session, newest), *projects)
        self.age(session.id, newest.id, minutes)
        return session

    def launch(self, guardian: str, title: str, *projects: Path, minutes: float = 0, pid: int | None = None) -> GuardianLaunch:
        # A conversation whose launcher is this test, or a given process.
        store = self.stores.sessions
        session = store.create_session(guardian, "claude", "claude-a", self.root)
        store.rename_session(session.id, title)
        conversation = session.conversations[0]
        launch = GuardianLaunch("claude", "claude-a", conversation.id, guardian, self.root.resolve(), session_id=session.id, conversation_id=conversation.id)
        publish_launch(self.home, launch)
        write_guardian_registration(self.home, launch.repo, pid=pid or os.getpid(), tool="claude", account="claude-a", launch_id=launch.launch_id, guardian=guardian)
        self.read_places(launch, *projects)
        self.age(session.id, conversation.id, minutes)
        return launch

    def read_places(self, launch: GuardianLaunch, *projects: Path) -> None:
        reads = Reads(self.stores.sessions, launch)
        for path in projects:
            reads.record(str(path), "tag", reads.generation, repository=path)

    def age(self, session: str, conversation: str, minutes: float) -> None:
        at = time.time() - 60 * minutes
        os.utime(self.stores.sessions.sessions_folder() / session / "conversations" / f"{conversation}.json", (at, at))

    def says(self, session: str, activity: str) -> None:
        # A conversation stands among the work only when its session says what it does.
        self.handoff(session, activity=activity)

    def handoff(self, session: str, *bullets: str, activity: str = "none", days: float = 0, rest: str = "") -> Path:
        # What a session saved, and how long ago.
        path = self.stores.sessions.sessions_folder() / session / "handoff.md"
        path.write_text("\n".join([f"## Now\nActivity: {activity}\n\n## Needs you", *bullets, rest]) + "\n", encoding="utf-8")
        at = time.time() - 86400 * days
        os.utime(path, (at, at))
        return path

    def run(
        self,
        id: str,
        guardian: str,
        project: Path | None,
        title: str | None,
        intent: str = "Customers need it.",
        *,
        account: str = "codex-a",
        tool: str = "codex",
        mode: str = "build",
        minutes: float = 0,
        state: str = "running",
        expected: int | None = None,
        task_key: str | None = None,
        claim_seconds: float = 60,
        watched: bool = True,
    ) -> None:
        began = time.time() - 60 * minutes
        files = dict.fromkeys(("worktree", "brief", "report", "stdout", "log", "fallback", "temp"), str(self.root / id))
        assert _journal.reserve(
            self.home,
            id,
            repo=str(project or ""),
            worktree_key=id,
            task=title,
            intent=intent,
            account=account,
            tool=tool,
            model=None,
            mode=mode,
            caller=guardian,
            launch_id="",
            expected_minutes=expected,
            requested_at=began,
            claim_seconds=claim_seconds,
            task_key=task_key,
            **files,
        )
        if state != "starting":
            me = psutil.Process()
            ended = began if state != "running" else None
            self.change(
                "UPDATE dispatches SET state = ?, runner_pid = ?, runner_started = ?, started_at = ?, ended_at = ? WHERE id = ?", state, me.pid, me.create_time() if watched else 1.0, began, ended, id
            )
        if project is None:
            self.change("UPDATE dispatches SET request = json_set(request, '$.repo', NULL) WHERE id = ?", id)

    def change(self, statement: str, *values: str | float | None) -> None:
        connection = sqlite3.connect(dispatch_journal(self.home))
        with connection:
            connection.execute(statement, values)
        connection.close()

    def letter(self, project: Path, text: str) -> None:
        self.letters.append(
            InboxRow(
                letter_id=f"{len(self.letters):032x}",
                source=Mailbox(guardian="stone"),
                destination=Mailbox(repository=project),
                first_line=text,
                saved_at=datetime(2026, 5, 4).astimezone().timestamp(),
                state="new",
                taken_guardian=None,
                taken_at=None,
                done_at=None,
                note=None,
                revision="0" * 16,
                reason="Waiting 2 days",
            )
        )


def drawn_home(root: Path) -> DashboardHome:
    # The home that both drawings of the design show.
    place = DashboardHome(root)
    for name in ("River", "Stone", "Fern", "Moss"):
        place.guardian(name)
    shop = place.project("shop", "Open the spring shop", "Payment")
    blog = place.project("blog", "Release 2", "Notes")
    place.project("garden", "Water plan", "Sensors")
    payment = place.launch("river", "Payment page", shop)
    notes = place.chat("stone", "Write the release notes", blog, minutes=9)
    place.handoff(payment.session_id, "- shop: Merge pull request 612 <https://example.com/shop/pull/612>", "  Tests are green.", activity="Waiting for hosted tests")
    place.handoff(notes.id, activity="Writing release notes")
    place.run("card-form-1", "river", shop, "Build the card form", "Customers cannot pay by card. This adds the form.", minutes=12, expected=30)
    place.run("login-1", "river", shop, "Check the login fix", "Confirms that the login fix can be merged.", account="claude-a", tool="claude", mode="review", minutes=4)
    place.run("hosts-1", "river", None, "Compare three hosts", "The owner chooses a host this week. This finds the facts.", state="done", minutes=2)
    place.letter(shop, "Which card brands do we accept?")
    return place


def answer(text: str) -> dict:
    data = json.loads(text)
    assert data["ok"], data
    return data["data"]
