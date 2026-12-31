import json
from pathlib import Path

from pydantic import TypeAdapter
from legion.services.post.channels import (
    ChannelChange,
    ChannelOverview,
    Ends,
    Kind,
    Mode,
    OrderConsent,
    PairPage,
    TopicChange,
)

from legion.host._post_client import PostClient
from legion.host._program_data import (
    NewProgram,
    ProgramAccess,
    TestMessage,
)
from legion.host._service_folder import ServiceFolder

CHANNELS = "/post/owner/channels"
_WAIT_FOR_COMMANDS = {"Prefer": "wait=2"}


class ChannelClient:
    # The owner's calls about Post channels.

    def __init__(self, client: PostClient) -> None:
        self.client = client

    @property
    def address_file(self) -> Path:
        return ServiceFolder(self.client.home).address

    def kinds(self) -> list[Kind]:
        with self.client.request("GET", f"{CHANNELS}/kinds") as response:
            return TypeAdapter(list[Kind]).validate_json(response.read())

    def pair(self, **data: str | dict[str, str] | None) -> PairPage:
        with self.client.request("POST", f"{CHANNELS}/pairing", content=json.dumps(data).encode()) as response:
            return PairPage.model_validate_json(response.read())

    def channels(self) -> list[ChannelOverview]:
        with self.client.request("GET", CHANNELS) as response:
            return TypeAdapter(list[ChannelOverview]).validate_json(response.read())

    def edit_option(self, channel: str, field: str, value: str) -> str:
        with self.client.request("PATCH", f"{CHANNELS}/{channel}/options", json={"field": field, "value": value}, timeout=90) as response:
            return TypeAdapter(str).validate_json(response.read())

    def find(self, channel: str) -> ChannelOverview | None:
        return next((item for item in self.channels() if item.id == channel), None)

    def add(self, program: NewProgram) -> ProgramAccess:
        with self.client.request("POST", CHANNELS, content=program.model_dump_json(by_alias=True).encode()) as response:
            return ProgramAccess.model_validate_json(response.read())

    def change(self, channel: str, change: ChannelChange) -> None:
        with self.client.request("PATCH", f"{CHANNELS}/{channel}", content=change.model_dump_json(by_alias=True).encode(), extra_headers=_WAIT_FOR_COMMANDS):
            pass

    def replace_key(self, channel: str) -> ProgramAccess:
        with self.client.request("POST", f"{CHANNELS}/{channel}/key") as response:
            return ProgramAccess.model_validate_json(response.read())

    def remove(self, channel: str, ends: frozenset[str | None]) -> str | None:
        with self.client.request("DELETE", f"{CHANNELS}/{channel}", content=Ends(ends=ends).model_dump_json().encode()) as response:
            return response.json()["warning"] if response.read() else None

    def change_topic(self, channel: str, topic: str | None, change: TopicChange) -> None:
        with self.client.request("PATCH", f"{CHANNELS}/{channel}/topics", params=_topic(topic), content=change.model_dump_json().encode(), extra_headers=_WAIT_FOR_COMMANDS):
            pass

    def remove_topic(self, channel: str, topic: str) -> None:
        with self.client.request("DELETE", f"{CHANNELS}/{channel}/topics", params=_topic(topic), extra_headers=_WAIT_FOR_COMMANDS):
            pass

    def allow_orders(self, channel: str, topic: str | None, revision: str) -> None:
        content = OrderConsent(revision=revision).model_dump_json().encode()
        with self.client.request("PUT", f"{CHANNELS}/{channel}/orders", params=_topic(topic), content=content):
            pass

    def withdraw_orders(self, channel: str, topic: str | None) -> None:
        with self.client.request("DELETE", f"{CHANNELS}/{channel}/orders", params=_topic(topic)):
            pass

    def resend(self, channel: str, entry: str) -> None:
        with self.client.request("POST", f"{CHANNELS}/{channel}/entries/{entry}/resend", extra_headers=_WAIT_FOR_COMMANDS):
            pass

    def send_test(self, channel: str, topic: str | None, mode: Mode) -> None:
        with self.client.request("POST", f"{CHANNELS}/{channel}/test", content=TestMessage(topic=topic, mode=mode).model_dump_json().encode()):
            pass


def _topic(topic: str | None) -> dict[str, str | int]:
    # No ID names the part outside the topics.
    return {} if topic is None else {"id": topic}
