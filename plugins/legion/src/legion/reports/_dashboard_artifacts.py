from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from unicodedata import normalize

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    View,
)
from legion.console._box import Box, ListFilter
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._view import Markdown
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


def pack_notes(packs: list[dict[str, str]]) -> list[Cell]:
    return [Cell(count(len(packs), "artifact"), role="muted")] if packs else []


def pack_links(packs: list[dict[str, str]], *, file_counts: bool = False) -> list[Lines | ListPiece]:
    if not packs:
        return []
    links: list[Lines | ListPiece] = [Lines([Cell("Artifacts", role="muted")])]
    for pack in packs:
        address = pack["address"]
        label = Cell(pack["title"], word_limit=file_counts)
        row = BoxRow(label, id=address, target=f"project:{address.rsplit('/', 1)[0]}")
        cells = [label, Cell(pack.get("file_count", ""), role="muted")] if file_counts else [label]
        links.append(ListPiece([], [cells], right_state=file_counts, opener=row))
    return links


def _user(project: str, item: ArtifactUser) -> dict[str, str]:
    key = f"{item.milestone_id}/{item.id}" if isinstance(item, Task) else item.id
    if isinstance(item, ClosedItem):
        return {"title": item.title, "place": f"{project}/{item.file}", "key": ""}
    page = f"backlog/{item.id}" if isinstance(item, BacklogItem) else f"goals/{work_key(item)}"
    return {"title": item.title, "place": f"{project}/{page}", "key": key}


def artifact_rows(data: Dashboard) -> ArtifactRows:
    project = data.project if data.project and data.project.id == data.artifact_owner else None
    users = project.artifact_uses if project else {}
    today = datetime.now().date()
    rows = []
    for pack in cast(list[dict], data.artifacts.get("packs", [])):
        identifier = pack["id"]
        address = f"{data.artifact_owner}/artifacts/{identifier}"
        files = [{**file, "kind": file_kind(file["name"]), "icon": file_icon(file["name"]), "address": f"{address}/{file['name']}", "sizeText": file_size(file["size"])} for file in pack["files"]]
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


def document_rows(data: Dashboard, *, browser: bool = False) -> dict:
    if (documents := data.project_documents) is None:
        return {"rows": [], "message": "Loading…", "failed": False}
    groups: dict[tuple[bool, str], list[dict]] = {}
    shelf = f"{data.artifact_owner}/documents"
    for file in documents.files:
        first, separator, relative = file.path.partition("/")
        name = relative or first
        groups.setdefault((not separator, first), []).append(
            {"name": name, "address": f"{shelf}/{file.path}", "sizeText": file_size(file.size), "kind": file_kind(name), "icon": file_icon(name), "version": file.version}
        )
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
        if browser:
            if root_file:
                row["sizeText"] = files[0]["sizeText"]
            else:
                inside = {file["name"].partition("/")[:2] for file in files}
                row["inside"] = [name for name, _ in sorted(inside, key=lambda entry: (not entry[1], entry[0].casefold(), entry[0]))]
        rows.append(row)
    return {"rows": rows, "message": documents.message, "failed": documents.failed}


def _file_row(data: Dashboard, file: dict) -> ListPiece:
    address = file["address"]
    label, size = Cell(file["name"]), Cell(file["sizeText"], role="muted")
    detail = None
    if file["kind"] in {"text", "markdown"}:
        opened = data.artifact_file
        if not opened or address != opened[0]:
            detail = View([Lines([Cell("Loading…", role="muted")])])
        elif (text := opened[1]) is None:
            detail = View([Lines([Cell(opened[2] or "", role="muted")])])
        else:
            detail = View([Markdown(text) if file["kind"] == "markdown" else Lines(text.expandtabs(4).splitlines())])
    shown = Cell("  ", parts=[label])
    return ListPiece([], [[shown, size]], right_state=True, opener=BoxRow(label, size, id=address, detail=detail, context=address, inline=True))


def _file_choices(data: Dashboard, files: list[dict]) -> list[Piece]:
    choices: list[Piece] = [Lines([Cell("Files", role="strong")]), *(_file_row(data, file) for file in files)]
    if not data.artifact_file or all(file["address"] != data.artifact_file[0] for file in files):
        choices.append(Lines([Cell("Enter on a file shows it here.", role="muted")]))
    return choices


def documents_box(data: Dashboard) -> Box:
    documents = document_rows(data)
    rows = []
    for row in documents["rows"]:
        title, subtitle = Cell(row["title"]), Cell(row["subtitle"], role="muted")
        meta = Cell(f"{row['value']} · {row['date']}", role="muted")
        detail = View([Lines([meta, subtitle, Cell()]), *_file_choices(data, row["files"])], frame_title=title.text)
        rows.append(
            BoxRow(
                title,
                Cell(row["value"], role="muted"),
                id=row["id"],
                notes=[Cell("  " + row["subtitle"], role="muted")],
                fit_notes=True,
                note_value=Cell(row["date"], role="muted"),
                mark=Cell("▱ " if row["mark"] == "folder" else "▤ "),
                search_text=normalize("NFC", row["searchText"].lower()),
                detail=detail,
            )
        )
    if documents["message"]:
        rows.append(BoxRow(Cell(documents["message"], role="muted")))
    return Box("documents", Cell("Documents"), rows, read_failed=documents["failed"], searchable=True)


def artifacts_view(data: Dashboard, reading: ArtifactRows) -> list[Piece]:
    rows = []
    for pack in reading.packs:
        description, tags = pack["subtitle"], pack["searchTags"]
        tag_line = " ".join("#" + tag for tag in tags)
        summary = "  ".join(filter(None, (" ".join(description.split()), tag_line)))
        title = Cell(pack["title"])
        meta = f"{pack['value']} · {pack['date']}"
        detail: list[Piece] = [Lines([Cell(meta, role="muted")])]
        if pack["usedBy"]:
            detail.append(Lines([Cell("Used by", role="muted")]))
            for user in pack["usedBy"]:
                label = Cell(user["title"])
                detail.append(ListPiece([], [[label]], opener=BoxRow(label, id=user["place"], context=user["place"])))
        detail.extend([Lines([Cell(description), Cell()]), *_file_choices(data, pack["files"])])
        rows.append(
            BoxRow(
                title,
                Cell(pack["value"], role="muted"),
                id=pack["address"],
                notes=[Cell("  " + summary, role="muted")],
                fit_notes=True,
                detail=View(detail, frame_title=title.text),
                mark=Cell("★ " if pack["pinned"] else "  "),
                search_text=normalize("NFC", f"{title.text} {description}".lower()),
                tags=tuple(normalize("NFC", tag.lower()) for tag in tags),
                list_tags=pack["tags"],
                note_value=Cell(pack["date"], role="muted"),
            )
        )
    pieces: list[Piece] = [Lines([Cell(problem["message"], role="low")]) for problem in reading.problems]
    empty = [] if pieces else [BoxRow(Cell("No artifacts yet.", role="muted"))]
    pieces.append(BoxGrid([[Box("artifacts", Cell("Artifacts"), rows or empty, Cell(reading.count), filters=reading.filters, searchable=True)]]))
    return pieces
