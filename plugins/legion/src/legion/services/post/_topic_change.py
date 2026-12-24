from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from legion.core._home import same_path
from legion.services.post._error import PostError
from legion.services.post._topic_data import PostData, Purpose, Topic


class Pick(PostData):
    # One change of the Guardians or repositories of a topic. "any" lifts the limit and "only" replaces it.

    action: Literal["any", "only", "add", "remove"]
    value: str = ""


class TopicChange(PostData):
    # What the owner changed about a topic, applied to the topic as it is now.

    name: str | None = None
    purpose: Purpose | None = None
    guardians: Pick | None = None
    repositories: Pick | None = None
    what_to_send: str | None = None  # Empty text clears it.
    what_comes_in: str | None = None

    def apply(self, topic: Topic) -> Topic:
        values = topic.model_dump()
        if self.purpose is not None and self.purpose != topic.purpose:
            # A new purpose starts with nothing chosen.
            values |= {
                "purpose": self.purpose,
                "guardians": frozenset() if self.purpose == "talk" else None,
                "repositories": frozenset() if self.purpose == "leave" else None,
                "what_to_send": None,
                "what_comes_in": None,
            }
        if self.name is not None:
            values["name"] = self.name
        if self.guardians is not None:
            values["guardians"] = self._picked(values["guardians"], self.guardians.action, self.guardians.value)
        if self.repositories is not None:
            values["repositories"] = self._repositories(values["repositories"], self.repositories)
        if self.what_to_send is not None:
            values["what_to_send"] = self.what_to_send or None
        if self.what_comes_in is not None:
            values["what_comes_in"] = self.what_comes_in or None
        if values["purpose"] == "follow" and "only" in {pick.action for pick in (self.guardians, self.repositories) if pick is not None}:
            raise PostError("Nothing changed. This topic is used for something else now.", code="conflict")
        try:
            return Topic.model_validate(values)
        except ValidationError:
            raise PostError("Send a valid topic change") from None

    def _repositories(self, current: frozenset[Path] | None, pick: Pick) -> frozenset[Path] | None:
        if pick.action == "remove" and current is not None:
            return frozenset(path for path in current if not same_path(path, Path(pick.value)))
        return self._picked(current, pick.action, Path(pick.value))

    @staticmethod
    def _picked[T](current: frozenset[T] | None, action: str, value: T) -> frozenset[T] | None:
        if action == "any":
            return None
        if action == "only":
            return frozenset({value})
        if action == "add":
            return (current or frozenset()) | {value}
        return None if current is None else current - {value}
