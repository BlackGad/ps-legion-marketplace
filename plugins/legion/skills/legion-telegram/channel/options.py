from pydantic import BaseModel, Field

BOT_KEY_FORMAT = r"^[0-9]+:[A-Za-z0-9_-]+$"


class ChannelOptions(BaseModel):
    bot_token: str = Field(
        title="Bot token",
        description="Make a bot with @BotFather in Telegram and paste its token here",
        pattern=BOT_KEY_FORMAT,
        json_schema_extra={"writeOnly": True},
    )
