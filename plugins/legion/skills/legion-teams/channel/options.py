from pydantic import BaseModel, Field


class ChannelOptions(BaseModel):
    client_id: str = Field(
        title="Client ID",
        description="Application (client) ID on the bot's Overview in Entra",
        json_schema_extra={"writeOnly": True},
    )
    tenant_id: str = Field(
        title="Tenant ID",
        description="Directory (tenant) ID on the bot's Overview in Entra",
        json_schema_extra={"writeOnly": True},
    )
    client_secret: str = Field(
        title="Client secret",
        description="The value shown when you add a client secret for the bot in Developer Portal",
        json_schema_extra={"writeOnly": True},
    )
