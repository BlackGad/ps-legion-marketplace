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
    came_from: str = ""  # the session whose handoff this one started with

    @property
    def ago(self) -> str:
        minutes = int((time.time() - self.used) / 60)
        if minutes < 1:
            return "just now"
        if minutes < 60:
            return f"{minutes} min ago"
        return f"{minutes // 60} h ago" if minutes < 1440 else "yesterday" if minutes < 2880 else f"{minutes // 1440} days ago"


@dataclass
class Guardian:
    duties: list[str]
    character: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class Memory:
    guardians: dict[str, Guardian] = field(default_factory=dict)
    sessions: list[Session] = field(default_factory=list)

    @classmethod
    def load(cls) -> "Memory":
        if not FILE.exists():
            return cls()
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return cls({name: Guardian(**own) for name, own in data["guardians"].items()}, [Session(**item) for item in data["sessions"]])

    @classmethod
    def sample(cls) -> "Memory":
        now = time.time()
        return cls(
            {
                "river": Guardian(["developer"], "calm and brief", ["Ask me before a merge.", "Show the result first, then the details."]),
                "stone": Guardian(["reviewer", "release news"], "strict but kind"),
            },
            [
                Session("7c1e", "river", "claude-a", r"C:\Projects\shop", "shop: payment page", now - 20 * 60),
                Session("b20d", "stone", "codex-a", r"C:\Projects\blog", "review of blog", now - 26 * 3600),
                Session("e94a", "river", "claude-b", r"C:\Projects\blog", "blog: search", now - 72 * 3600),
            ],
        )

    def save(self) -> None:
        FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def continued_as(self, session_id: str) -> Session | None:
        return next((item for item in self.sessions if item.came_from == session_id), None)

    def recent(self, everything: bool = False) -> list[Session]:
        """Of a session and the one that continued it elsewhere, only the newest, unless everything is asked for."""
        return sorted((item for item in self.sessions if everything or not self.continued_as(item.id)), key=lambda item: (not item.pinned, -item.used))

    def session(self, session_id: str) -> Session | None:
        return next((item for item in self.sessions if item.id == session_id), None)

    def remove(self, session_id: str) -> None:
        self.sessions = [item for item in self.sessions if item.id != session_id]
        self.save()

    def go_on(self, session: Session, name: str) -> Session:
        """The same session on its own account; elsewhere a new one with a copy of the handoff."""
        if name != session.account:
            session = Session(self.new_id(), session.guardian, name, session.folder, session.work, pinned=session.pinned, came_from=session.id)
            self.sessions.append(session)
        session.used = time.time()
        self.save()
        return session

    def new_id(self) -> str:
        while self.session(new := secrets.token_hex(2)):
            pass
        return new
