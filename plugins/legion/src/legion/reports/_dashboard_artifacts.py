from dataclasses import dataclass
from typing import cast
from unicodedata import normalize

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    View,
)
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.reports._dashboard_work import count
from legion.reports._inbox_view import file_size
from legion.services.artifacts._file_kinds import file_kind
from legion.services.dashboard._models import Dashboard, ProjectDetails


@dataclass
class ArtifactRows:
    packs: list[dict]
    problems: list[dict[str, str]]

    @property
    def count(self) -> str:
        return "Not known" if self.problems and not self.packs else str(len(self.packs))


PacksByItem = dict[str, list[dict[str, str]]]


def packs_by_item(rows: ArtifactRows) -> PacksByItem:
    grouped: PacksByItem = {}
    for pack in rows.packs:
        if item := pack.get("workItem"):
            grouped.setdefault(item, []).append({"title": pack["title"], "address": pack["address"], "file_count": count(len(pack["files"]), "file")})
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


def _work_titles(project: ProjectDetails) -> dict[str, str]:
    roadmap = project.roadmap
    goals = [goal for goal in roadmap.goals if goal.status not in {"done", "dropped"}]
    milestones = [*roadmap.milestones, *(item for goal in goals for item in goal.milestones or [])]
    milestones = [item for item in milestones if item.status not in {"done", "dropped"}]
    tasks = [*roadmap.tasks, *(task for item in milestones for task in item.tasks or [])]
    titles = {item.id: item.title for item in [*project.backlog_items, *goals, *milestones]}
    titles.update({f"{task.milestone_id}/{task.id}": task.title for task in tasks if task.status not in {"done", "dropped"}})
    return titles


def artifact_rows(data: Dashboard) -> ArtifactRows:
    titles = _work_titles(data.project) if data.project else {}
    rows = []
    for pack in cast(list[dict], data.artifacts.get("packs", [])):
        identifier = pack["id"]
        address = f"{data.artifact_owner}/artifacts/{identifier}"
        files = [{**file, "kind": file_kind(file["name"]), "address": f"{address}/{file['name']}", "sizeText": file_size(file["size"])} for file in pack["files"]]
        rows.append({**pack, "date": f"{identifier[:4]}-{identifier[4:6]}-{identifier[6:8]}", "address": address, "files": files, "workTitle": titles.get(pack.get("workItem", ""))})
    return ArtifactRows(rows, cast(list[dict[str, str]], data.artifacts.get("problems", [])))


def document_rows(data: Dashboard) -> dict | None:
    if (documents := data.project_documents) is None:
        return None
    folders: dict[str, list[dict]] = {}
    shelf = f"{data.artifact_owner}/artifacts"
    for file in documents.files:
        first, separator, relative = file.path.partition("/")
        folder, name = f"docs/{first}" if separator else "docs", relative or first
        folders.setdefault(folder, []).append(
            {"name": name, "address": f"{shelf}/docs/{file.path}", "size": file.size, "sizeText": file_size(file.size), "kind": file_kind(name), "version": file.version}
        )
    return {
        "folders": [{"title": name, "address": f"{shelf}/{name}", "files": files} for name, files in sorted(folders.items())],
        "message": documents.message,
        "failed": documents.failed,
    }


def _file_row(data: Dashboard, file: dict) -> ListPiece:
    address = file["address"]
    label, size = Cell(file["name"]), Cell(file["sizeText"], role="muted")
    detail = None
    if file["kind"] in {"text", "markdown"}:
        opened = data.artifact_file
        content = Cell(opened[2] or opened[1] or "") if opened and address == opened[0] else Cell("Loading…", role="muted")
        detail = View([Lines([label, size, content])])
    return ListPiece([], [[label, size]], right_state=True, opener=BoxRow(label, size, id=address, detail=detail, context=address))


def artifacts_view(data: Dashboard, reading: ArtifactRows) -> list[Piece]:
    rows = []
    for pack in reading.packs:
        description, tags = pack.get("description") or "", pack["tags"]
        tag_line = " ".join("#" + tag for tag in tags)
        notes = [Cell(text, role="muted") for text in (description, tag_line) if text]
        title = Cell(pack["title"], role="title")
        mark = Cell("★ ", role="strong") if pack["pinned"] else Cell()
        lines: list[str | Cell] = [title, pack["date"], *notes]
        if work := pack["workTitle"]:
            lines.append(Cell(f"Belongs to · {work}", role="muted"))
        detail: list[Piece] = [Lines(lines)]
        detail.extend(_file_row(data, file) for file in pack["files"])
        rows.append(
            BoxRow(
                title,
                Cell(pack["date"], role="muted"),
                id=pack["address"],
                notes=notes,
                detail=View(detail),
                mark=mark,
                search_text=normalize("NFC", f"{title.text} {description}".lower()),
                tags=tuple(normalize("NFC", tag.lower()) for tag in tags),
            )
        )
    pieces: list[Piece] = [Lines([Cell(problem["message"], role="low")]) for problem in reading.problems]
    boxes = []
    if rows:
        boxes.append(Box("artifacts", Cell("All"), rows))
    elif not pieces:
        pieces.append(Lines([], empty="No artifacts yet."))
    if (documents := document_rows(data)) is not None:
        folders = [
            BoxRow(Cell(folder["title"]), Cell(str(len(folder["files"])), role="muted"), id=folder["address"], detail=View([_file_row(data, file) for file in folder["files"]]))
            for folder in documents["folders"]
        ]
        message = documents["message"]
        intro = [Cell(message, role="muted")] if message else []
        boxes.append(Box("project-documents", Cell("Project documents"), folders, intro=intro, read_failed=documents["failed"]))
    if boxes:
        pieces.append(BoxGrid([boxes]))
    return pieces
