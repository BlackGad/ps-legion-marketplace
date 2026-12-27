from pydantic import BaseModel


class EmojiNotice(BaseModel):
    emoji: str
    message: str
