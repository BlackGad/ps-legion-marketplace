from pydantic import AwareDatetime, BaseModel, Field

from legion.services.post.channels import ChannelHealth


class Health(BaseModel):
    pid: int = Field(gt=0)
    started_at: AwareDatetime
    version: str = Field(pattern=r"^[a-zA-Z0-9.+!_-]+$")
    post_available: bool = False
    post_error: str | None = None
    channels: list[ChannelHealth] | None = None
    port_warning: str | None = Field(default=None, exclude_if=lambda warning: warning is None)
