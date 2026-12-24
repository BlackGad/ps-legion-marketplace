from pydantic import BaseModel, ConfigDict

from legion.services.post import Mailbox, Manifest, Message


class PostSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    destination: Mailbox
    message_id: str
    manifest: Manifest
    reply_to: str | None = None


class TopicSubmission(Message):
    manifest: Manifest
