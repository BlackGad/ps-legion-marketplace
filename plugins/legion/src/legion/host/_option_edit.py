from pydantic import Field, SecretStr

from legion.services.post.letters import PostData


class OptionEdit(PostData):
    field: str
    value: SecretStr = Field(repr=False)
