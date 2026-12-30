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
            grouped.setdefault(item, []).append({"title": pack["title"], "address": pack["address"]})
    return grouped


def pack_notes(packs: list[dict[str, str]]) -> list[Cell]:
    return [Cell(count(len(packs), "artifact"), role="muted")] if packs else []


def pack_links(packs: list[dict[str, str]]) -> list[Lines | ListPiece]:
    if not packs:
        return []
    links: list[Lines | ListPiece] = [Lines([Cell("Artifacts", role="muted")])]
    for pack in packs:
        address = pack["address"]
        label = Cell(pack["title"])
        row = BoxRow(label, id=address, target=f"project:{address.rsplit('/', 1)[0]}")
        links.append(ListPiece([], [[label]], opener=row))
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


def artifacts_view(data: Dashboard, reading: ArtifactRows) -> list[Piece]:
    rows = []
    for pack in reading.packs:
        description, tags = pack.get("description") or "", tuple(pack["tags"])
        notes = [Cell(description, role="muted"), Cell(" ".join("#" + tag for tag in tags), role="muted")]
        title = Cell(pack["title"], role="title")
        mark = Cell("★ ", role="owner") if pack["pinned"] else Cell()
        lines: list[str | Cell] = [title, pack["date"], *(note for note in notes if note.text)]
        if work := pack["workTitle"]:
            lines.append(Cell(f"Belongs to · {work}", role="muted"))
        detail: list[Piece] = [Lines(lines)]
        for file in pack["files"]:
            address = file["address"]
            label, size = Cell(file["name"]), Cell(file["sizeText"], role="muted")
            file_detail = None
            if file["kind"] in {"text", "markdown"}:
                opened = data.artifact_file
                content = Cell(opened[2] or opened[1] or "") if opened and address == opened[0] else Cell("Loading…", role="muted")
                file_detail = View([Lines([label, size, content])])
            row = BoxRow(label, size, id=address, detail=file_detail, context=address)
            detail.append(ListPiece([], [[label, size]], right_state=True, opener=row))
        rows.append(
            BoxRow(
                title,
                Cell(pack["date"], role="muted"),
                id=pack["address"],
                notes=[note for note in notes if note.text],
                detail=View(detail),
                mark=mark,
                search_text=normalize("NFC", f"{title.text} {description}".lower()),
                tags=tuple(normalize("NFC", tag.lower()) for tag in tags),
            )
        )
    pieces: list[Piece] = [Lines([Cell(problem["message"], role="low")]) for problem in reading.problems]
    if rows:
        pieces.append(BoxGrid([[Box("artifacts", Cell("All"), rows)]]))
    elif not pieces:
        pieces.append(Lines([], empty="No artifacts yet."))
    return pieces
