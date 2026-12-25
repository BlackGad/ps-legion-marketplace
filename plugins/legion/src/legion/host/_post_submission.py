from pydantic import BaseModel, ConfigDict, Field

from legion.services.post.channels import Message
from legion.services.post.letters import Mailbox, Manifest


class PostSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    destination: Mailbox
    message_id: str
    manifest: Manifest
    reply_to: str | None = None


class Reaction(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    emoji: str = Field(min_length=1, pattern=r"^\S+$")  # One word or name; the channel knows which.


class TopicSubmission(Message):
    manifest: Manifest
