from pathlib import PurePosixPath

from legion.core._text import decode_text

TEXT_LIMIT = 256 * 1024
PAGE_LIMIT = 5 * 1024**2
FILE_LIMIT = 100 * 1024**2
NOT_TEXT = "This file is not readable text."
TOO_LARGE = "This text is too large to show here."
FILE_TOO_LARGE = "This file is too large to show here."
READ_FAILED = "This file could not be read. Try again."


def size_limit(name: str, *, download: bool = False) -> tuple[int, str]:
    if download:
        return FILE_LIMIT, FILE_TOO_LARGE
    kind = file_kind(name)
    if kind in {"text", "markdown"}:
        return TEXT_LIMIT, TOO_LARGE
    if kind in {"page", "svg"}:
        return PAGE_LIMIT, FILE_TOO_LARGE
    return FILE_LIMIT, FILE_TOO_LARGE


def file_text(data: bytes) -> tuple[str | None, str | None]:
    if len(data) > TEXT_LIMIT:
        return None, TOO_LARGE
    try:
        value, _ = decode_text(data)
    except UnicodeError:
        return None, NOT_TEXT
    return (None, NOT_TEXT) if "\0" in value else (value, None)


_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".mov": "video/quicktime",
}


def media_type(name: str) -> str | None:
    return _MEDIA_TYPES.get(PurePosixPath(name).suffix.lower())


def file_kind(name: str) -> str:
    ending = PurePosixPath(name).suffix.lower()
    if ending in {".md", ".markdown"}:
        return "markdown"
    if ending == ".svg":
        return "svg"
    if ending in {".html", ".htm"}:
        return "page"
    if mime := _MEDIA_TYPES.get(ending):
        return {"image": "picture", "audio": "sound", "video": "video"}[mime.split("/", 1)[0]]
    return "text"


def file_icon(name: str) -> str:
    ending = PurePosixPath(name).suffix.lower()
    if ending in {".json", ".yaml", ".yml", ".css", ".js"}:
        return "yaml" if ending == ".yml" else ending[1:]
    kind = file_kind(name)
    return {"markdown": "md", "svg": "image", "picture": "image", "page": "html", "sound": "audio", "video": "video"}.get(kind, "txt")
