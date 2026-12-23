"""Demo memory of channels: one JSON file beside the demo. Nothing real is read or written."""
import json
import os
import secrets
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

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
    waiting: bool = False  # prepared by a script, a person has not allowed it yet

    def allows(self, guardian: str, repo: str | None) -> bool:
        if self.waiting or self.purpose not in ("talk", "follow"):
            return False
        return (not self.guardians or guardian in self.guardians) and (not self.repos or (repo is not None and os.path.normcase(repo) in map(os.path.normcase, self.repos)))


class OldIds(Exception):
    """The Guardian named ids it does not have now. Nothing is sent and it gets the current list."""


@dataclass
class State:
    pairs: dict[str, str] = field(default_factory=dict)  # address -> channel id
    places: list[Place] = field(default_factory=list)
    abilities: dict[str, list[str]] = field(default_factory=dict)  # address of an own program -> what the person allowed it

    @classmethod
    def load(cls) -> "State":
        if not FILE.exists():
            return cls()
        data = json.loads(FILE.read_text(encoding="utf-8"))
        places = [Place(**item) for item in data["places"]]
        return cls(data["pairs"], places, data.get("abilities", {}))

    @classmethod
    def sample(cls) -> "State":
        bot = "@my_test_bot"
        places = [
            Place("a001", bot, None, "talk", ["river"]),
            Place("cf4b", bot, "shop", "follow", repos=[r"C:\Projects\shop"], send="releases and anything that is broken", send_id="4f1c"),
            Place("9a1e", bot, "reviews", "talk", ["stone"], orders=True),
            Place("b002", "build.example", None, "mail", repos=[r"C:\Projects\blog"]),
        ]
        return cls({bot: "telegram", "build.example": "alerts"}, places)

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
        used = {place.id for place in self.places} | {place.send_id for place in self.places}
        while (new := secrets.token_hex(2)) in used:
            pass
        return new

    def with_send(self, place: Place, text: str) -> Place:
        text = " ".join(text.split())
        return place if text == place.send else replace(place, send=text, send_id=self.new_id() if text else "")

    def replace(self, new: Place) -> None:
        self.places = [new if place.id == new.id else place for place in self.places]
        self.save()

    def choices(self, guardian: str, repo: str | None) -> dict[str, str]:
        """What this Guardian sees in its context: id -> what to send."""
        return {place.send_id: place.send for place in self.places if place.send and place.allows(guardian, repo)}

    def route(self, guardian: str, repo: str | None, ids: list[str]) -> list[Place]:
        if set(ids) - set(self.choices(guardian, repo)):
            raise OldIds
        return [place for place in self.places if place.allows(guardian, repo) and (not place.send or place.send_id in ids)]
