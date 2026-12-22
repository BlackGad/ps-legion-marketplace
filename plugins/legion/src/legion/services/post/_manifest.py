import re
from itertools import chain
from typing import Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from legion.services.post._part import (
    MAX_FILES,
    MAX_PACK_BYTES,
    PART_ID,
    Part,
)


_INLINE = re.compile(r"\]\(\s*(?:<([^>\n]+)>|([^\s)]*))")
_REFERENCE = re.compile(r"(?m)^ {0,3}\[[^\]\n]+\]:[ \t]*(?:\r?\n[ \t]*)?(?:<([^>\n]+)>|(\S+))")
_TAG = re.compile(r"(?i)<[a-z][^<>]*>")
_HTML = re.compile(r"""(?i)\s(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_EXPLICIT = re.compile(r"""(?i)(?<![\w:/])(?:https?://|cid:|file:)[^\s<>()\[\]"'`]*""")


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")

    text: str = Field(max_length=MAX_PACK_BYTES)
    parts: list[Part] = Field(default_factory=list, max_length=MAX_FILES)

    @model_validator(mode="after")
    def check_references(self) -> Self:
        ids = {part.part_id for part in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("Duplicate part ID in the manifest")
        attributes = (_HTML.finditer(tag[0]) for tag in _TAG.finditer(self.text))
        links = chain(_INLINE.finditer(self.text), _REFERENCE.finditer(self.text), chain.from_iterable(attributes))
        for match in links:
            target = next(group for group in match.groups() if group is not None)
            self._check_target(target, ids)
        for match in _EXPLICIT.finditer(self.text):
            self._check_target(match[0].rstrip(".,;!?"), ids)
        return self

    @staticmethod
    def _check_target(target: str, ids: set[str]) -> None:
        scheme = target.partition(":")[0].lower()
        if scheme == "cid":
            part_id = target[4:]
            if not re.fullmatch(PART_ID, part_id) or part_id not in ids:
                raise ValueError("Text refers to a missing or invalid part ID")
            return
        if scheme in {"http", "https"} and urlsplit(target).hostname:
            return
        raise ValueError("Use a web link or a cid reference to a part in the letter")

    def ordered(self) -> Self:
        copy = type(self)(text=self.text, parts=self.parts)
        copy.parts.sort(key=lambda part: part.part_id)
        return copy
