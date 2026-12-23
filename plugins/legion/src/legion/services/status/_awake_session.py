from pydantic import BaseModel, ConfigDict


class AwakeSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str | None
    repository: str
    channel: str | None
