from pydantic import BaseModel, ConfigDict, Field

from legion.services.post import Mailbox, Manifest, Message


class PostSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    destination: Mailbox
    message_id: str
    manifest: Manifest
    reply_to: str | None = None


class Reaction(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    emoji: str = Field(min_length=1, max_length=32, pattern=r"^\S+$")


class TopicSubmission(Message):
    manifest: Manifest
