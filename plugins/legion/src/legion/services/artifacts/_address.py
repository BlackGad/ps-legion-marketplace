def valid_document_path(path: str) -> bool:
    return "\0" not in path and all(part not in {"", ".", ".."} for part in path.split("/"))


def artifact_address(place: str) -> tuple[str, str, str] | None:
    parts = place.split("/", 3)
    if not 2 <= len(parts) <= 4 or not all(parts) or parts[1] != "artifacts":
        return None
    owner, _, pack, name = [*parts, "", ""][:4]
    if pack == "docs":
        return (owner, pack, name) if not owner.startswith("guardian:") and name and valid_document_path(name) else None
    if name in {".", ".."} or "/" in name:
        return None
    return owner, pack, name
