from pathlib import PurePosixPath

TEXT_LIMIT = 256 * 1024
PAGE_LIMIT = 5 * 1024**2
FILE_LIMIT = 100 * 1024**2
NOT_TEXT = "This file is not readable text."
TOO_LARGE = "This text is too large to show here."
FILE_TOO_LARGE = "This file is too large to show here."
READ_FAILED = "This file could not be read. Try again."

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
    if ending in {".html", ".htm", ".svg"}:
        return "page"
    if mime := _MEDIA_TYPES.get(ending):
        return {"image": "picture", "audio": "sound", "video": "video"}[mime.split("/", 1)[0]]
    return "text"
