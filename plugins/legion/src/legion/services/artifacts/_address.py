import re

from legion.core._strategy_models import TIMESTAMP_ID_PATTERN


def valid_document_path(path: str) -> bool:
    return "\0" not in path and all(part not in {"", ".", ".."} for part in path.split("/"))


def artifact_address(place: str) -> tuple[str, str, str] | None:
    parts = place.split("/", 3)
    if not 2 <= len(parts) <= 4 or not all(parts) or parts[1] != "artifacts":
        return None
    owner, _, pack, name = [*parts, "", ""][:4]
    if (pack and not re.fullmatch(TIMESTAMP_ID_PATTERN, pack)) or (name and not valid_document_path(name)):
        return None
    return owner, pack, name


def document_address(place: str) -> tuple[str, str] | None:
    owner, _, rest = place.partition("/")
    page, separator, name = rest.partition("/")
    if owner and not owner.startswith("guardian:") and page == "documents" and (not separator or valid_document_path(name)):
        return owner, name
    return None
