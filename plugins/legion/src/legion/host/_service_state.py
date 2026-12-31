from typing import Literal

import pydantic

from legion.core._service_contract import LOOPBACK
from legion.host._health import Health


class ServiceState(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(hide_input_in_errors=True)

    host: Literal["127.0.0.1"] = LOOPBACK
    port: int = pydantic.Field(ge=1, le=65535)
    health: Health
    key: pydantic.SecretStr

    @pydantic.field_validator("key")
    @classmethod
    def check_key(cls, key: pydantic.SecretStr) -> pydantic.SecretStr:
        value = key.get_secret_value()
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise ValueError("invalid service key")
        return key

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def authorization(self) -> str:
        return f"Bearer {self.key.get_secret_value()}"
