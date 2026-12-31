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
from legion.reports._dashboard_work import count
from legion.reports._inbox_view import file_size
from legion.services.artifacts._file_kinds import file_icon, file_kind
from legion.services.dashboard._models import Dashboard, ProjectDetails


@dataclass
class ArtifactRows:
    packs: list[dict]
    problems: list[dict[str, str]]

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
    today = datetime.now().date()
    rows = []
    for pack in cast(list[dict], data.artifacts.get("packs", [])):
        identifier = pack["id"]
        address = f"{data.artifact_owner}/artifacts/{identifier}"
        files = [{**file, "kind": file_kind(file["name"]), "icon": file_icon(file["name"]), "address": f"{address}/{file['name']}", "sizeText": file_size(file["size"])} for file in pack["files"]]
        day = datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC).astimezone().date()
        date = "today" if day == today else f"{day.day} {day:%B}" + (f" {day.year}" if day.year != today.year else "")
        rows.append({**pack, "date": date, "address": address, "files": files, "fileCount": count(len(files), "file"), "usedBy": []})
    reading = ArtifactRows(rows, cast(list[dict[str, str]], data.artifacts.get("problems", [])))
    by_address = {pack["address"]: pack for pack in rows}
    for item, links in packs_by_item(reading).items():
        if title := titles.get(item):
            for link in links:
                by_address[link["address"]]["usedBy"].append(title)
    return reading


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


def _file_row(data: Dashboard, file: dict, *, inline: bool = False) -> ListPiece:
    address = file["address"]
    label, size = Cell(file["name"]), Cell(file["sizeText"], role="muted")
    detail = None
    if file["kind"] in {"text", "markdown"}:
        opened = data.artifact_file
        if inline and opened and address == opened[0] and opened[1] is not None:
            text = opened[1]
            detail = View([Markdown(text) if file["kind"] == "markdown" else Lines(text.expandtabs(4).splitlines())])
        else:
            content = Cell(opened[2] or opened[1] or "") if opened and address == opened[0] else Cell("Loading…", role="muted")
            detail = View([Lines([content] if inline else [label, size, content])])
    shown = Cell("  ", parts=[label]) if inline else label
    return ListPiece([], [[shown, size]], right_state=True, opener=BoxRow(label, size, id=address, detail=detail, context=address, inline=inline))


def artifacts_view(data: Dashboard, reading: ArtifactRows) -> list[Piece]:
    rows = []
    for pack in reading.packs:
        description, tags = pack.get("description") or "", pack["tags"]
        tag_line = " ".join("#" + tag for tag in tags)
        summary = "  ".join(filter(None, (" ".join(description.split()), tag_line)))
        title = Cell(pack["title"])
        meta = f"{pack['fileCount']} · {pack['date']}"
        if pack["usedBy"]:
            meta += " · belongs to " + ", ".join(pack["usedBy"])
        detail: list[Piece] = [Lines([Cell(meta, role="muted"), Cell(description), Cell(), Cell("Files", role="strong")])]
        detail.extend(_file_row(data, file, inline=True) for file in pack["files"])
        if not data.artifact_file or all(file["address"] != data.artifact_file[0] for file in pack["files"]):
            detail.append(Lines([Cell("Enter on a file shows it here.", role="muted")]))
        rows.append(
            BoxRow(
                title,
                Cell(pack["fileCount"], role="muted"),
                id=pack["address"],
                notes=[Cell("  " + summary, role="muted")],
                fit_notes=True,
                detail=View(detail, frame_title=title.text),
                mark=Cell("★ " if pack["pinned"] else "  "),
                search_text=normalize("NFC", f"{title.text} {description}".lower()),
                tags=tuple(normalize("NFC", tag.lower()) for tag in tags),
                list_tags=("all", "pinned") if pack["pinned"] else ("all",),
                note_value=Cell(pack["date"], role="muted"),
            )
        )
    pieces: list[Piece] = [Lines([Cell(problem["message"], role="low")]) for problem in reading.problems]
    empty = [] if pieces else [BoxRow(Cell("No artifacts yet.", role="muted"))]
    boxes = [Box("artifacts", Cell("Artifacts"), rows or empty, Cell(reading.count), filters=reading.filters)]
    if (documents := document_rows(data)) is not None:
        folders = [
            BoxRow(Cell(folder["title"]), Cell(str(len(folder["files"])), role="muted"), id=folder["address"], detail=View([_file_row(data, file) for file in folder["files"]]))
            for folder in documents["folders"]
        ]
        message = documents["message"]
        intro = [Cell(message, role="muted")] if message else []
        boxes.append(Box("project-documents", Cell("Project documents"), folders, intro=intro, read_failed=documents["failed"]))
    pieces.append(BoxGrid([boxes]))
    return pieces
