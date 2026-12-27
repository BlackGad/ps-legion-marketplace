import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator

from legion.services.post._error import PostError
from legion.services.post._topic_data import PostData


class ChannelOption(PostData):
    type: Literal["string"]
    title: str = Field(min_length=1)
    description: str = ""
    write_only: bool = Field(default=False, alias="writeOnly")
    required: bool = False
    enum: list[str] = Field(default_factory=list)
    default: str | None = None
    pattern: str = ""

    @model_validator(mode="after")
    def check_schema(self) -> "ChannelOption":
        if self.enum and len(set(self.enum)) != len(self.enum):
            raise ValueError("Choose distinct values for the field")
        if self.pattern:
            re.compile(self.pattern)
        if self.write_only and self.default is not None:
            raise ValueError("A hidden field cannot have a default")
        if self.default:
            self.check(self.default)
        return self

    def check(self, value: str) -> None:
        if not value:
            if self.required:
                raise PostError(f"Enter {self.title}")
            return
        if self.enum and value not in self.enum:
            raise PostError(f"Choose a value for {self.title}")
        if self.pattern and not re.search(self.pattern, value):
            raise PostError(f"{self.title} is in the wrong format")


def channel_fields(schema: object, path: Path) -> dict[str, ChannelOption]:
    try:
        if not isinstance(schema, dict) or schema.get("type") != "object" or set(schema) - {"type", "title", "description", "properties", "required"}:
            raise ValueError
        if any(not isinstance(schema.get(key, ""), str) for key in ("title", "description")):
            raise ValueError
        properties = schema["properties"]
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list) or any(name not in properties for name in required):
            raise ValueError
        if any(not isinstance(field, dict) or "required" in field or field.get("enum") == [] or field.get("default", "") is None for field in properties.values()):
            raise ValueError
        return {name: ChannelOption.model_validate({**field, "required": name in required}, strict=True) for name, field in properties.items()}
    except (KeyError, TypeError, ValueError, re.error):
        raise ValueError(f"Invalid channel options schema: {path}") from None


def channel_values(fields: Mapping[str, ChannelOption], values: Mapping[str, SecretStr]) -> dict[str, str]:
    if values.keys() - fields.keys():
        raise PostError("Choose fields from this channel's options")
    result = {}
    for name, field in fields.items():
        entered = values.get(name)
        value = entered.get_secret_value() if entered is not None else ""
        field.check(value)
        if resolved := value or field.default:
            result[name] = resolved
    return result
