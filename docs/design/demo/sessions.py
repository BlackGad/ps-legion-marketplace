"""Demo memory of `legion`: Guardians, their duties and sessions. Nothing real is read or written."""
import json
import os
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

FILE = Path(os.environ.get("LEGION_DEMO_HOME", Path(__file__).parent)) / "legion-state.json"


@dataclass
class Account:
    name: str
    tool: str
    left: int  # percent of the 5 hours
    hours: int  # until the 5 hours renew
    week: int
    week_hours: int
    paid: str
    month: int | None = None
    month_hours: int = 0
    shares: str = ""  # the account whose subscription, and so whose limits, this one uses

    @property
    def renews(self) -> str:
        return f"in {self.hours} hours"


ACCOUNTS = [
    Account("claude-a", "Claude Code", 62, 2, 41, 72, "off"),
    Account("codex-a", "Codex", 88, 4, 73, 120, "12 credits"),
    Account("claude-b", "Claude Code", 0, 3, 35, 144, "off"),
    Account("copilot-a", "Copilot", 90, 3, 64, 96, "off", 18, 216),
    Account("claude-c", "Claude Code", 62, 2, 41, 72, "off", shares="claude-a"),
    Account("codex-b", "Codex", 88, 4, 73, 120, "12 credits", shares="codex-a"),
]


def account(name: str) -> Account | None:
    return next((item for item in ACCOUNTS if item.name == name), None)


@dataclass
class Session:
    id: str
    guardian: str
    account: str
    folder: str
    work: str = ""
    used: float = field(default_factory=time.time)
    pinned: bool = False
    launch: str = ""
    chat: str = ""
    handoff: str = ""
    declined: list[str] = field(default_factory=list)
    conversation: list[str] = field(default_factory=list)
    history: bool = True
    came_from: str = ""  # the session whose handoff this one started with

    @property
    def call_id(self) -> str:
        return f"{self.id}-{self.launch}"

    @property
    def ago(self) -> str:
        minutes = int((time.time() - self.used) / 60)
        if minutes < 1:
            return "active just now"
        if minutes < 60:
            return f"active {minutes} min ago"
        hours = minutes // 60
        if hours < 24:
            return f"active {hours} {'hour' if hours == 1 else 'hours'} ago"
        days = hours // 24
        return f"active {days} {'day' if days == 1 else 'days'} ago"


@dataclass
class Guardian:
    duties: list[str]
    character: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class Memory:
    guardians: dict[str, Guardian] = field(default_factory=dict)
    sessions: list[Session] = field(default_factory=list)
    sealed: list[str] = field(default_factory=list)
    compaction_declined: dict[str, int] = field(default_factory=dict)
    note_backups: dict[str, list[str]] = field(default_factory=dict)
    accounts_ready: bool = True
    deleted_ids: list[str] = field(default_factory=list)

    @classmethod
    def load(cls) -> "Memory":
        if not FILE.exists():
            return cls()
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return cls({name: Guardian(**own) for name, own in data["guardians"].items()}, [Session(**item) for item in data["sessions"]], data.get("sealed", []), data.get("compaction_declined", {}), data.get("note_backups", {}), data.get("accounts_ready", True), data.get("deleted_ids", []))

    @classmethod
    def sample(cls) -> "Memory":
        now = time.time()
        return cls(
            {
                "river": Guardian(["developer", "release news"], "calm and brief", ["Ask me before a merge.", "Show the result first, then the details."]),
                "stone": Guardian(["reviewer", "release news"], "strict but kind"),
                "fern": Guardian(["editor"], "plain and careful"),
            },
            [
                Session("7c1e", "river", "claude-a", "shop", "shop: payment page", now - 20 * 60),
                Session("b20d", "stone", "codex-a", "blog", "review of blog", now - 26 * 3600),
                Session("e94a", "river", "claude-b", "blog", "blog: search", now - 72 * 3600),
            ],
        )

    def save(self) -> None:
        FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def continued_as(self, session_id: str) -> Session | None:
        return next((item for item in self.sessions if item.came_from == session_id), None)

    def recent(self, everything: bool = False) -> list[Session]:
        """Of a session and the one that continued it elsewhere, only the newest, unless everything is asked for."""
        return sorted((item for item in self.sessions if everything or item.pinned or not self.continued_as(item.id)), key=lambda item: (not item.pinned, -item.used))

    def session(self, session_id: str) -> Session | None:
        return next((item for item in self.sessions if item.id == session_id), None)

    def remove(self, session_id: str) -> None:
        self.sessions = [item for item in self.sessions if item.id != session_id]
        self.deleted_ids.append(session_id)
        self.save()

    def go_on(self, session: Session, name: str, chat: str = "", copy: bool = False) -> Session:
        if copy or name != session.account or not session.history:
            session = Session(self.new_id(), session.guardian, name, session.folder, session.work,
                              handoff=session.handoff, came_from=session.id)
        if session not in self.sessions:
            self.sessions.append(session)
        session.launch = secrets.token_hex(3)
        session.chat = chat or f"console-{session.id}"
        session.used = time.time()
        self.save()
        return session

    def caller(self, call_id: str, chat: str = "") -> Session | None:
        session = self.session(call_id.partition("-")[0])
        if session and session.launch and session.call_id == call_id and (not chat or session.chat == chat):
            return session
        return None

    def new_id(self) -> str:
        while (new := secrets.token_hex(2)) in self.deleted_ids or self.session(new):
            pass
        return new
