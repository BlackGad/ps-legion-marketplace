from pydantic import Field

from legion.services.post._topic_data import PostData


class OwnerEmoji(PostData):
    message: str = Field(min_length=1, max_length=256)
    topic: str | None = Field(default=None, max_length=128)
    emoji: str | None = Field(pattern=r"^\S+$", max_length=64)
    writer: str | None = Field(default=None, max_length=256)
    place: str | None = Field(default=None, max_length=256)
