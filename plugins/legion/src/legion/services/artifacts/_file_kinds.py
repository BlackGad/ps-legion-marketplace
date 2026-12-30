from pathlib import PurePosixPath

TEXT_LIMIT = 256 * 1024
NOT_TEXT = "This file is not readable text."
TOO_LARGE = "This text is too large to show here."
READ_FAILED = "This file could not be read. Try again."

_OTHER_ENDINGS = {
    "picture": {"png", "jpg", "jpeg", "gif", "webp"},
    "sound": {"ogg", "oga", "opus", "mp3", "wav", "m4a", "flac"},
    "video": {"mp4", "webm", "ogv", "mov"},
    "page": {"html", "htm", "svg"},
}


def file_kind(name: str) -> str:
    ending = PurePosixPath(name).suffix.lower().removeprefix(".")
    if ending in {"md", "markdown"}:
        return "markdown"
    return next((kind for kind, endings in _OTHER_ENDINGS.items() if ending in endings), "text")
