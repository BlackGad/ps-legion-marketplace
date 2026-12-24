from dataclasses import dataclass
from typing import BinaryIO

from legion.services.post._part import Part


@dataclass(frozen=True)
class Attachment:
    part: Part
    stream: BinaryIO
