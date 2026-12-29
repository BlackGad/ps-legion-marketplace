def artifact_address(place: str) -> tuple[str, str, str] | None:
    parts = place.split("/")
    if not 2 <= len(parts) <= 4 or not all(parts) or parts[1] != "artifacts":
        return None
    owner, _, pack, name = [*parts, "", ""][:4]
    if name in {".", ".."}:
        return None
    return owner, pack, name
