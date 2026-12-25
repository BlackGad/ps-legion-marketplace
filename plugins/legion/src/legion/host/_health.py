from pydantic import AwareDatetime, BaseModel, Field


class Health(BaseModel):
    pid: int = Field(gt=0)
    started_at: AwareDatetime
    version: str = Field(pattern=r"^[a-zA-Z0-9.+!_-]+$")
    post_available: bool = False
    post_error: str | None = None
