from pathlib import Path

from pydantic import TypeAdapter

from legion.host._post_client import PostClient
from legion.host._program_data import (
    NewProgram,
    ProgramAccess,
    ProgramSettings,
    TestMessage,
)
from legion.host._service_folder import ServiceFolder
from legion.services.post import ChannelOverview, Topic

CHANNELS = "/post/owner/channels"


class ChannelClient:
    # The owner's calls about own program channels.

    def __init__(self, client: PostClient) -> None:
        self.client = client

    @property
    def address_file(self) -> Path:
        return ServiceFolder(self.client.home).address

    def channels(self) -> list[ChannelOverview]:
        with self.client.request("GET", CHANNELS) as response:
            return TypeAdapter(list[ChannelOverview]).validate_json(response.read())

    def find(self, channel: str) -> ChannelOverview | None:
        return next((item for item in self.channels() if item.id == channel), None)

    def add(self, program: NewProgram) -> ProgramAccess:
        with self.client.request("POST", CHANNELS, content=program.model_dump_json(by_alias=True).encode()) as response:
            return ProgramAccess.model_validate_json(response.read())

    def change(self, channel: str, settings: ProgramSettings) -> None:
        with self.client.request("PUT", f"{CHANNELS}/{channel}", content=settings.model_dump_json(by_alias=True).encode()):
            pass

    def replace_key(self, channel: str) -> ProgramAccess:
        with self.client.request("POST", f"{CHANNELS}/{channel}/key") as response:
            return ProgramAccess.model_validate_json(response.read())

    def remove(self, channel: str) -> None:
        with self.client.request("DELETE", f"{CHANNELS}/{channel}"):
            pass

    def save_topic(self, channel: str, topic: Topic) -> None:
        # A topic status from the list carries more than the topic itself.
        saved = topic.model_dump_json(include=set(Topic.model_fields)).encode()
        with self.client.request("PUT", f"{CHANNELS}/{channel}/topics", content=saved):
            pass

    def remove_topic(self, channel: str, topic: str) -> None:
        with self.client.request("DELETE", f"{CHANNELS}/{channel}/topics", params={"id": topic}):
            pass

    def resend(self, channel: str, entry: str) -> None:
        with self.client.request("POST", f"{CHANNELS}/{channel}/entries/{entry}/resend"):
            pass

    def send_test(self, channel: str, topics: list[str | None]) -> None:
        with self.client.request("POST", f"{CHANNELS}/{channel}/test", content=TestMessage(topics=topics).model_dump_json().encode()):
            pass
