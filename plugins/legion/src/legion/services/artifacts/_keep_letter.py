from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from legion.core import _files
from legion.core._home import repo_key
from legion.core._strategy_models import TITLE_LIMIT
from legion.services.artifacts._packs import Packs, copy_names
from legion.services.post.letters import (
    Envelope,
    Letter,
    PostError,
    one_line,
)


def letter_home(letter: Envelope) -> str | None:
    if project := letter.destination.repository:
        return repo_key(project)
    guardian = letter.taken_guardian or letter.destination.guardian or (letter.source.guardian if letter.source else None)
    return f"guardian:{guardian}" if guardian else None


def letter_pack_id(letter: Envelope) -> str:
    return f"{datetime.fromtimestamp(letter.saved_at, UTC):%Y%m%d-%H%M%S}-{letter.letter_id[:4]}"


def _copy_contents(letter: Letter, text: bytes) -> dict[str, tuple[int, str]]:
    parts = letter.manifest.parts
    names = copy_names(iter(["letter.txt", *(part.display_name for part in parts)]))
    return dict(zip(names, [(len(text), sha256(text).hexdigest()), *((part.size, part.digest) for part in parts)], strict=True))


def letter_is_saved(packs: Packs, letter: Letter) -> bool:
    identifier = letter_pack_id(letter.envelope)
    return packs.find(identifier) is not None and packs.matching_copy(identifier, _copy_contents(letter, letter.manifest.text.encode())) is not None


def keep_letter(
    packs: Packs,
    letter: Letter,
    name_of: Callable[[str], str],
    save_part: Callable[[str, Path], None],
    read_again: Callable[[], Letter],
    *,
    authorize: Callable[[], None] | None = None,
) -> dict[str, object]:
    manifest, envelope = letter.manifest, letter.envelope
    first_file = manifest.parts[0].display_name
    first_line = next((line.strip() for line in manifest.text.splitlines() if line.strip()), "")
    title = (first_line or one_line(first_file) or "Letter")[:TITLE_LIMIT].rstrip()
    sender = envelope.source_name or envelope.topic_name or "Unknown sender"
    if envelope.source and envelope.source.guardian:
        sender = name_of(envelope.source.guardian)
    day = datetime.fromtimestamp(envelope.saved_at, UTC).astimezone().date()
    date = f"{day.day} {day:%B %Y}"
    description = f"From a letter of {one_line(sender)[:150]}, {date}"
    text = manifest.text.encode()
    files = _copy_contents(letter, text)
    parts = dict(zip(list(files)[1:], manifest.parts, strict=True))

    def save(name: str, path: Path) -> None:
        if name == "letter.txt":
            _files.write_bytes(path, text)
        else:
            save_part(parts[name].part_id, path)

    def confirm() -> None:
        if letter_home(read_again().envelope) != letter_home(envelope):
            raise PostError("Nothing is at this address.", code="missing")
        if authorize is not None:
            authorize()

    return {"pack": packs.create_with_files(letter_pack_id(envelope), title, description, files, save, confirm)}
