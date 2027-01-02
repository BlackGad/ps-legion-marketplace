import argparse
import os
import shutil
import subprocess
from dataclasses import asdict, replace
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from dashboard_home import (
    GOAL,
    MILESTONE,
    DashboardHome,
    drawn_home,
)
from legion.core._home import repo_key
from legion.core._launch_writer import publish_launch
from legion.host._dashboard_door import PAGE
from legion.reports._dashboard_letters import letter_rows
from strategy_fixtures import (
    SMALL_GOAL,
    item,
    seed_small_request,
    write_json,
    write_tasks,
)
from test_dashboard import (
    artifact,
    browser_read,
    commit_document,
    document_git,
    read,
)


def read_pages(home: DashboardHome, project: str) -> dict[str, dict]:
    pages = ("goals", "backlog", "history", "documents", "artifacts")
    readings = {place: browser_read(home, place) for place in ("", project, "guardian:stone", *(f"{project}/{page}" for page in pages))}
    lists = (
        readings[f"{project}/goals"]["display"]["project"]["goals_page"],
        readings[f"{project}/backlog"]["display"]["project"]["backlog"],
        readings[f"{project}/history"]["display"]["history"],
    )
    for listing in lists:
        for row in listing["rows"]:
            readings[row["place"]] = browser_read(home, row["place"])
    place = f"{project}/goals/milestone:{GOAL}/{MILESTONE}"
    readings[place] = browser_read(home, place)
    return readings


def fixture(root: Path) -> dict:
    home = drawn_home(root)
    first_letter = home.letters[0]
    home.letters[0] = first_letter.model_copy(update={"destination": first_letter.destination.model_copy(update={"guardian": "stone"})})
    shop = root / "shop"
    project = repo_key(shop)
    state = shop / ".legion/state"
    milestone = state / f"goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(milestone, GOAL, MILESTONE, [("1", "Check payment", "active", None), ("2", "Confirm stock", "waiting", "stock count")])
    home.letter(shop, "Please check the receipt")
    ask = home.launch("stone", "Review the payment changes", shop, minutes=5)
    home.handoff(ask.session_id, "- shop: Read the payment changes\n  Two checks remain.\n  Answers: Done | Later")
    older = home.launch("stone", "Read older notes", shop, minutes=9)
    home.handoff(older.session_id, "- shop: Read the older notes", days=3)
    publish_launch(home.home, replace(older, story="Checked the payment form.\n\nThe receipts still need a review.", story_at=datetime.now(UTC).timestamp()))
    home.run("receipts-1", "stone", shop, "Check the receipt")
    single = browser_read(home, project)
    other = "20260501-100200-b002"
    write_json(milestone.parent / other / "milestone.json", item(other, "Refunds", "active", goalId=GOAL))
    write_tasks(milestone.parent / other, GOAL, other, [("1", "Set up refunds", "active", None)])
    for suffix, title, status, extra in (
        ("a002", "Polish receipts", "paused", {"pauseNote": "After launch"}),
        ("a003", "Improve confirmations", "waiting", {"waitingOn": "Copy review"}),
        ("a004", "Plan bundles", "planned", {}),
    ):
        key = f"20260502-100000-{suffix}"
        write_json(state / f"goals/{key}/goal.json", item(key, title, status, **extra))
    seed_small_request(shop)
    write_json(state / f"goals/{SMALL_GOAL}/milestones/{other}/milestone.json", item(other, "Tidy labels", "planned", goalId=SMALL_GOAL))
    backlog = "20260502-100000-c001"
    write_json(state / f"backlog/{backlog}.json", item(backlog, "Offer gift cards", "open", origin="owner", reason="Wait for launch"))
    closed = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    history = state / "history"
    history.mkdir(exist_ok=True)
    for outcome, title in (("done", "First checkout"), ("dropped", "Old form")):
        (history / f"20260504-1000-goal-{outcome}.md").write_text(
            f'---\nlegion-history: 1\nkind: "goal"\nid: "{GOAL}"\ntitle: "{title}"\noutcome: "{outcome}"\nclosed: "{closed}"\nresult: "Saved summary."\nreason: "Replaced by the checkout."\n---\n',
            encoding="utf-8",
        )
    pack = artifact(shop, "Launch evidence")
    for name in ("note.txt", "picture.png", "preview.html", "sound.wav"):
        (pack / name).write_text("File fixture", encoding="utf-8")
    document_git(shop, "init", "-q")
    for name in ("note.txt", "picture.png", "preview.html", "sound.wav"):
        commit_document(shop, f"docs/guides/{name}", "File fixture")

    readings = read_pages(home, project)
    readings["letters"] = deepcopy(readings[""])
    letters = letter_rows(read(home), home.letters, lambda _: 0, [])
    letters["filters"] = [asdict(entry) for entry in letters["filters"]]
    readings["letters"]["display"]["letters"] = letters
    for reading in readings.values():
        reading["display"]["answers"] = {}
        reading["token"] = {"name": "My phone", "right": "read and answer"}

    all_work = readings[""]
    request = next(need for need in all_work["data"]["needs"] if need.get("answers"))
    older_need = next(need for need in all_work["data"]["needs"] if need["id"] != request["id"] and "older notes" in need["text"])
    for reading in readings.values():
        for need in reading["data"]["needs"]:
            if need["id"] == older_need["id"]:
                need["older"] = True

    variants = {"one": single}
    for name, place in (("inbox-unreadable", ""), ("repair", "guardian:stone"), ("roadmap-unavailable", project)):
        variants[name] = deepcopy(readings[place])
    variants["inbox-unreadable"]["data"]["letters"] = None
    variants["repair"]["display"]["guardian_repairs"] = {"ids": ["stone"], "mark": "needs repair", "detail": "Repair the Guardian registration."}
    unavailable = variants["roadmap-unavailable"]
    unavailable["data"].pop("project")
    unavailable["display"].pop("project")
    unavailable["data"]["problems"].append({"about": "project", "id": project, "message": "Roadmap not available"})
    artifact(shop, "Launch evidence", pinned=True)
    variants["pinned"] = browser_read(home, f"{project}/artifacts")
    garden = home.project("market")
    variants["no-goal"] = browser_read(home, repo_key(garden))
    variants["quiet"] = deepcopy(all_work)
    variants["quiet"]["data"]["runs"] = []
    for guardian in variants["quiet"]["data"]["guardians"]:
        guardian["conversations"] = []
    variants["quiet"]["display"]["overview"] = {"project": [], "guardian": [], "accounts": [], "now": {"running": 0}}
    return {
        "readings": readings,
        "variants": variants,
        "project": project,
        "garden": repo_key(garden),
        "question": request["id"],
        "milestone": f"milestone:{GOAL}/{MILESTONE}",
    }


def find_chrome() -> str | None:
    if found := next((path for name in ("chrome", "google-chrome", "chromium") if (path := shutil.which(name))), None):
        return found
    installed = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe"
    return str(installed) if installed.is_file() else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture dashboard states in Chrome and compare PNGs with an earlier run.")
    parser.add_argument("output", type=Path)
    parser.add_argument("--page", type=Path, help="Read a saved PAGE template, such as the branch's starting page.")
    parser.add_argument("--compare", type=Path, help="Compare PNGs and reuse this run's fixture unless --fixture is given.")
    parser.add_argument("--fixture", type=Path, help="Use saved fixture JSON when the compared runs need different display fields.")
    args = parser.parse_args()
    if args.compare and args.output.resolve() == args.compare.resolve():
        parser.error("The output and comparison directories must differ.")
    chrome = find_chrome()
    if chrome is None:
        parser.error("Chrome is required.")
    args.output.mkdir(parents=True, exist_ok=True)
    fixture_file = args.output / "fixture.json"
    source = args.fixture or (args.compare / fixture_file.name if args.compare else None)
    if source:
        print("Reusing a saved fixture and capturing the dashboard in Chrome.", flush=True)
        if source.resolve() != fixture_file.resolve():
            shutil.copyfile(source, fixture_file)
    else:
        print("Preparing the dashboard fixture and capturing it in Chrome.", flush=True)
        with TemporaryDirectory(dir=args.output, prefix="home-") as folder:
            write_json(fixture_file, fixture(Path(folder)))
    (args.output / "page.html").write_text(args.page.read_text("utf-8") if args.page else PAGE, encoding="utf-8")
    command = ["node", str(Path(__file__).with_suffix(".mjs")), chrome, str(args.output.resolve())]
    if args.compare:
        command.append(str(args.compare.resolve()))
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
