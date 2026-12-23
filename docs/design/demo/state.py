"""Demo memory of channels: one JSON file beside the demo. Nothing real is read or written."""
import hashlib
import json
import os
import secrets
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PureWindowsPath

from channels import CHANNELS
from channels._contract import Channel

FILE = Path(os.environ.get("LEGION_DEMO_HOME", Path(__file__).parent)) / "demo-state.json"


@dataclass
class Place:
    """One topic of a channel, or the channel itself. It is used for one purpose.

    talk: messages of one Guardian (about one repository or any), and yours go to it.
    follow: messages that match; an empty list means "any". `send` says in free words what should come here:
            a Guardian reads it and names its id when a message fits. Without it everything comes.
    mail: yours go to the mailbox of one repository.
    """

    id: str
    address: str
    topic: str | None = None
    purpose: str | None = None
    guardians: list[str] = field(default_factory=list)
    repos: list[str] = field(default_factory=list)  # absolute folders on this computer
    send: str = ""
    send_id: str = ""  # new for every new text, so an old meaning is never used
    orders: bool = False
    revision: int = 0
    last_writer: str = ""
    waiting: bool = False  # prepared by a script, a person has not allowed it yet

    def allows(self, guardian: str, repo: str | None) -> bool:
        if self.waiting or self.purpose not in ("talk", "follow"):
            return False
        return (not self.guardians or guardian in self.guardians) and (not self.repos or (repo is not None and os.path.normcase(repo) in map(os.path.normcase, self.repos)))


@dataclass
class Letter:
    id: str
    text: str
    sender: str
    guardian: str = ""
    repo: str = ""
    taken: str = ""
    level: str = "Information"
    age: str = "just now"
    source: str = ""
    first: str = ""
    handled: bool = False
    asked: bool = False
    passed: list[str] = field(default_factory=list)
    conversation: list[str] = field(default_factory=list)
    source_revision: int = 0
    first_address: str = ""
    result: bool = False
    reply_session: str = ""

    @property
    def address(self) -> str:
        return f"{self.guardian} · {self.repo}" if self.guardian and self.repo else self.guardian or self.repo


class OldIds(Exception):
    """The Guardian named ids it does not have now. Nothing is sent and it gets the current list."""


@dataclass
class State:
    pairs: dict[str, str] = field(default_factory=dict)  # address -> channel id
    places: list[Place] = field(default_factory=list)
    abilities: dict[str, list[str]] = field(default_factory=dict)  # address of an own program -> what the person allowed it

    letters: list[Letter] = field(default_factory=list)
    changing_keys: dict[str, str] = field(default_factory=dict)
    failed: dict[str, list[str]] = field(default_factory=dict)
    prepared: dict[str, Place] = field(default_factory=dict)

    @classmethod
    def load(cls) -> "State":
        if not FILE.exists():
            return cls()
        data = json.loads(FILE.read_text(encoding="utf-8"))
        places = [Place(**item) for item in data["places"]]
        return cls(data["pairs"], places, data.get("abilities", {}),
                   [Letter(**item) for item in data.get("letters", [])],
                   data.get("changing_keys", {}), data.get("failed", {}),
                   {key: Place(**value) for key, value in data.get("prepared", {}).items()})

    @classmethod
    def sample(cls) -> "State":
        bot = "@my_test_bot"
        places = [
            Place("a001", bot, None, "talk", ["river"]),
            Place("cf4b", bot, "shop", "follow", repos=[r"X:\demo\shop"], send="releases and anything that is broken", send_id="4f1c"),
            Place("9a1e", bot, "reviews", "talk", ["stone"], orders=True),
            Place("b002", "build.example", None, "mail", repos=[r"X:\demo\blog"]),
        ]
        return cls({bot: "telegram", "build.example": "alerts", "fern.example": "program"}, places + [
            Place("c003", "fern.example", None, "talk", ["fern"]),
        ], {"fern.example": ["incoming", "outgoing"]}, [
            Letter("101a", "Review the checkout change.", "owner", "river", "shop", "7c1e", "Order", "20 min ago", "a001",
                   conversation=["owner: Review the checkout change.", "river: I asked stone to review it."]),
            Letter("101b", "The checkout review passed.", "stone", "river", "shop", "7c1e", age="10 min ago", first="101a", result=True),
            Letter("101c", "Proofread the welcome page.", "owner", repo="blog", age="1 h ago"),
            Letter("101d", "The preview moved.", "owner", "fern", "blog", age="2 h ago"),
            Letter("101e", "Keep the old wording.", "owner", "fern", "blog", handled=True),
            Letter("101f", "Where did the draft go?", "owner", repo="old-blog", age="yesterday"),
        ], failed={bot: ["shop · A release notice could not be delivered."]})

    def save(self) -> None:
        FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def channel(self, address: str) -> Channel:
        channel = CHANNELS[self.pairs[address]]
        if address not in self.abilities:
            return channel
        can = self.abilities[address]
        return replace(channel, topics="topics" in can, incoming="incoming" in can, outgoing="outgoing" in can, orders="incoming" in can)

    def of(self, address: str) -> list[Place]:
        return [place for place in self.places if place.address == address]

    def place(self, place_id: str) -> Place | None:
        return next((place for place in self.places if place.id == place_id), None)

    def find(self, address: str, topic: str | None) -> Place | None:
        return next((place for place in self.of(address) if place.topic == topic), None)

    def add(self, address: str, topic: str | None = None) -> Place:
        place = Place(self.new_id(), address, topic)
        self.places.append(place)
        self.save()
        return place

    def new_id(self) -> str:
        used = {place.id for place in self.places} | {place.send_id for place in self.places} | {letter.id for letter in self.letters}
        while (new := secrets.token_hex(2)) in used:
            pass
        return new

    def with_send(self, place: Place, text: str) -> Place:
        text = " ".join(text.split())
        return place if text == place.send else replace(place, send=text, send_id=self.new_id() if text else "")

    def replace(self, new: Place) -> None:
        old = self.place(new.id)
        if old and (old.purpose, old.guardians, old.repos) != (new.purpose, new.guardians, new.repos):
            new = replace(new, orders=False, revision=old.revision + 1, last_writer="")
        if old and old.orders and not new.orders:
            self.end_orders(old)
        self.places = [new if place.id == new.id else place for place in self.places]
        self.save()

    def end_orders(self, place: Place) -> None:
        place.orders = False
        for letter in self.unfinished():
            if letter.source == place.id and letter.level == "Order":
                letter.level = "Information"

    def unfinished(self) -> list[Letter]:
        return [letter for letter in self.letters if not letter.handled]

    def linked(self, letter: Letter) -> list[Letter]:
        first = letter.first or letter.id
        if letter.first and not letter.result:
            return [letter]
        return [item for item in self.unfinished() if item.id == first or (item.first == first and item.result)]

    def give(self, letters: list[Letter], guardian: str) -> None:
        for letter in letters:
            if not letter.first_address:
                letter.first_address = letter.address
            if letter.guardian != guardian:
                letter.level, letter.source = "Information", ""
            letter.conversation.append(f"owner gave this letter to {guardian}.")
            letter.guardian, letter.taken = guardian, ""
        self.save()

    def incoming(self, place: Place, message: str, stale: bool = False, reply_to: str = "") -> str:
        if stale:
            return "This topic changed. Please send it again."
        if place.waiting or place.purpose not in ("talk", "mail"):
            return "Nobody reads this topic."
        level = "Information" if place.purpose == "mail" else "Order" if place.orders else "Owner's word"
        self.letters.append(Letter(self.new_id(), message, "owner", (place.guardians or [""])[0],
                                  PureWindowsPath((place.repos or [""])[0]).name,
                                  reply_to or place.last_writer, level=level, source=place.id, source_revision=place.revision))
        self.save()
        return f"Letter accepted · {level}"

    def version(self, guardian: str, repo: str | None) -> str:
        reachable = [(p.id, p.revision, p.send_id) for p in self.places if p.allows(guardian, repo)]
        return hashlib.sha256(repr((guardian, repo, reachable)).encode()).hexdigest()[:8]

    def choices(self, guardian: str, repo: str | None) -> dict[str, str]:
        """What this Guardian sees in its context: id -> what to send."""
        return {place.send_id: place.send for place in self.places if place.send and place.allows(guardian, repo)}

    def route(self, guardian: str, repo: str | None, ids: list[str], version: str | None = None) -> list[Place]:
        if (version is not None and version != self.version(guardian, repo)) or set(ids) - set(self.choices(guardian, repo)):
            raise OldIds
        return [place for place in self.places if place.allows(guardian, repo) and (not place.send or place.send_id in ids)]
