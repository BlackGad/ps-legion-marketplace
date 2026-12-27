from pydantic import SecretStr

from legion.services.post.letters import PostData


class OptionEdit(PostData):
    field: str
    value: SecretStr
