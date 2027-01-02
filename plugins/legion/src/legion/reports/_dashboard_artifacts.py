from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from legion.console._list_filter import ListFilter
from legion.core._strategy_models import BacklogItem, ClosedItem, Task
from legion.reports._dashboard_work import count
from legion.reports._inbox_view import file_size
from legion.services.artifacts._file_kinds import file_icon, file_kind
from legion.services.dashboard._item_detail import work_key
from legion.services.dashboard._models import Dashboard
from legion.services.strategy._read import ArtifactUser


@dataclass
class ArtifactRows:
    packs: list[dict]
    problems: list[dict[str, str]]

    @property
    def links(self) -> dict[str, dict[str, str]]:
        return {pack["identifier"]: {"title": pack["title"], "address": pack["address"], "file_count": pack["value"]} for pack in self.packs}

    @property
    def count(self) -> str:
        return "Not known" if self.problems and not self.packs else str(len(self.packs))

    @property
    def filters(self) -> list[ListFilter]:
        filters = [ListFilter("all", "All", len(self.packs))]
        if pinned := sum(bool(pack["pinned"]) for pack in self.packs):
            filters.append(ListFilter("pinned", "Pinned", pinned))
        return filters


PacksByItem = dict[str, list[dict[str, str]]]


def packs_by_item(rows: ArtifactRows) -> PacksByItem:
    grouped: PacksByItem = {}
    links = rows.links
    for pack in rows.packs:
        for user in pack["usedBy"]:
            if key := user["key"]:
                grouped.setdefault(key, []).append(links[pack["identifier"]])
    return grouped


def _user(project: str, item: ArtifactUser) -> dict[str, str]:
    key = f"{item.milestone_id}/{item.id}" if isinstance(item, Task) else item.id
    if isinstance(item, ClosedItem):
        return {"title": item.title, "place": f"{project}/{item.file}", "key": ""}
    page = f"backlog/{item.id}" if isinstance(item, BacklogItem) else f"goals/{work_key(item)}"
    return {"title": item.title, "place": f"{project}/{page}", "key": key}


def file_row(name: str, size: int, address: str) -> dict[str, str]:
    return {"name": name, "kind": file_kind(name), "icon": file_icon(name), "address": address, "sizeText": file_size(size)}


def artifact_rows(data: Dashboard) -> ArtifactRows:
    project = data.project if data.project and data.project.id == data.artifact_owner else None
    users = project.artifact_uses if project else {}
    today = datetime.now().date()
    rows = []
    for pack in cast(list[dict], data.artifacts.get("packs", [])):
        identifier = pack["id"]
        address = f"{data.artifact_owner}/artifacts/{identifier}"
        files = [{**file, **file_row(file["name"], file["size"], f"{address}/{file['name']}")} for file in pack["files"]]
        day = datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC).astimezone().date()
        date = "today" if day == today else f"{day.day} {day:%B}" + (f" {day.year}" if day.year != today.year else "")
        rows.append(
            {
                "id": "pack:" + address,
                "address": address,
                "title": pack["title"],
                "subtitle": pack.get("description") or "",
                "tags": ("all", "pinned") if pack["pinned"] else ("all",),
                "searchTags": pack["tags"],
                "pinned": pack["pinned"],
                "date": date,
                "files": files,
                # The page's search also finds a file by its name.
                "searchText": " ".join([pack["title"], pack.get("description") or "", *(file["name"] for file in files)]),
                "value": count(len(files), "file"),
                "identifier": identifier,
                "usedBy": [_user(data.artifact_owner, item) for item in users.get(identifier, [])],
            }
        )
    return ArtifactRows(rows, cast(list[dict[str, str]], data.artifacts.get("problems", [])))


def document_rows(data: Dashboard) -> dict:
    if (documents := data.project_documents) is None:
        return {"rows": [], "message": "Loading…", "failed": False}
    groups: dict[tuple[bool, str], list[dict]] = {}
    shelf = f"{data.artifact_owner}/documents"
    for file in documents.files:
        first, separator, relative = file.path.partition("/")
        name = relative or first
        groups.setdefault((not separator, first), []).append({**file_row(name, file.size, f"{shelf}/{file.path}"), "version": file.version})
    rows = []
    for (root_file, name), files in sorted(groups.items()):
        kind = "file-text" if root_file else "folder"
        row = {
            "id": f"document:{kind}:{name}",
            "title": name,
            "subtitle": "Document of the project" if root_file else "Folder in the project's documents",
            "mark": f"file-{files[0]['icon']}" if root_file else kind,
            "files": files,
            "value": count(len(files), "file"),
            "date": "last saved state",
            "searchText": " ".join(file["address"].removeprefix(shelf + "/") for file in files),
        }
        if root_file:
            row["sizeText"] = files[0]["sizeText"]
        else:
            inside = {file["name"].partition("/")[:2] for file in files}
            row["inside"] = [name for name, _ in sorted(inside, key=lambda entry: (not entry[1], entry[0].casefold(), entry[0]))]
        rows.append(row)
    return {"rows": rows, "message": documents.message, "failed": documents.failed}
