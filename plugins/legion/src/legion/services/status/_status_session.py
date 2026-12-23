from datetime import datetime

from pydantic import BaseModel, ConfigDict


class StatusSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    repository: str
    channel: str | None
    last_activity: datetime
