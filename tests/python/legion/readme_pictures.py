# Make the dashboard pictures of the README again, from an invented shop:
#   uv run --project plugins/legion --frozen --extra host --group dev python tests/python/legion/readme_pictures.py
# It needs Node and Chrome. The texts beside the pictures are in README.md.
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import cast

import uvicorn
from dashboard_home import GOAL, MILESTONE, DashboardHome
from dashboard_pictures import find_chrome
from fastapi import FastAPI
from legion.core._home import repo_key
from legion.core._launch_writer import publish_launch
from legion.host._dashboard_door import DashboardDoor
from legion.reports._limits_view import BrowserSubscription, browser_limits
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from legion.services.post.letters import OwnerAnswers
from strategy_fixtures import item, write_json

REPOSITORY = Path(__file__).resolve().parents[3]
IMAGES = REPOSITORY / "docs/images"
SCRATCH = REPOSITORY / ".legion/temp/readme-pictures"
DRAWING_PACK = "20261231-100000-a001"


def work(identifier: str, title: str, status: str, description: str, **more: str) -> dict:
    return item(identifier, title, status, description=description, **more)


def roadmap(project: Path, goal_id: str, goal: str, why: str, milestones: list[tuple[str, str, str, str]], tasks: tuple[tuple[str, str, str, str], ...] = ()) -> None:
    folder = project / ".legion/state/goals" / goal_id
    write_json(folder / "goal.json", work(goal_id, goal, "active", why))
    for identifier, title, status, description in milestones:
        milestone = folder / "milestones" / identifier
        write_json(milestone / "milestone.json", work(identifier, title, status, description, goalId=goal_id))
        if status == "active" and tasks:
            for number, task, state, text in tasks:
                write_json(milestone / "tasks" / f"{number}.json", work(number, task, state, text, goalId=goal_id, milestoneId=identifier))
            write_json(milestone / "tasks/order.json", [number for number, *_ in tasks])
    write_json(folder / "milestones/order.json", [identifier for identifier, *_ in milestones])


def pack(project: Path, identifier: str, title: str, description: str, files: dict[str, str], **more: object) -> None:
    folder = project / ".legion/docs" / identifier
    write_json(folder / "index.json", {"title": title, "description": description, **more})
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")


def drawing() -> str:
    def box(x: int, y: int, title: str, note: str, color: str = "#3B4D63") -> str:
        return (
            f'<rect x="{x}" y="{y}" width="196" height="74" rx="10" fill="#101B2B" stroke="{color}" stroke-width="2"/>'
            f'<text x="{x + 98}" y="{y + 32}" font-size="20" font-weight="600" fill="#E8EEF6">{title}</text>'
            f'<text x="{x + 98}" y="{y + 56}" font-size="15" fill="#8C9BAE">{note}</text>'
        )

    def arrow(path: str, color: str = "#00CADD") -> str:
        return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2.5" marker-end="url(#{color[1:]})"/>'

    markers = "".join(
        f'<marker id="{color}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10z" fill="#{color}"/></marker>'
        for color in ("00CADD", "F06474")
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 450" font-family="Segoe UI, sans-serif" text-anchor="middle">'
        f'<defs>{markers}</defs><rect width="480" height="450" fill="#080D18"/>'
        '<text x="240" y="34" font-size="19" font-weight="600" fill="#E8EEF6">How a card payment goes</text>'
        + box(20, 62, "Cart", "total, tax, shipping")
        + box(264, 62, "Card form", "hosted by the provider")
        + box(264, 196, "Bank check", "asks for a code")
        + box(20, 196, "Order saved", "only after payment", "#58C98B")
        + box(20, 330, "Receipt mail", "within one minute", "#58C98B")
        + box(264, 330, "Try again", "the cart is kept", "#F06474")
        + arrow("M216 99H260")
        + arrow("M362 136V192")
        + arrow("M264 233H220")
        + arrow("M118 270V326")
        + arrow("M398 270V326", "#F06474")
        + '<text x="430" y="303" font-size="14" fill="#F06474">refused</text>'
        + '<text x="146" y="303" font-size="14" fill="#58C98B">paid</text></svg>'
    )


def goals(shop: Path, blog: Path) -> None:
    roadmap(
        shop,
        GOAL,
        "Open the spring shop",
        "Customers can order and pay online from March.",
        [
            ("20260501-100100-b000", "Catalogue", "done", "Every product with its price."),
            ("20260501-100100-b00a", "Cart", "done", "Customers collect what they want."),
            (MILESTONE, "Payment", "active", "Customers pay by card and get a receipt."),
            ("20260501-100100-b002", "Shipping", "planned", "Parcels with a tracking link."),
            ("20260501-100100-b003", "Spring look", "planned", "New colours and photos."),
        ],
        (
            ("1", "Price totals", "done", "Tax and discounts add up."),
            ("3", "Card form", "active", "The page where a customer enters the card."),
            ("4", "Receipts", "active", "A mail after each payment."),
            ("5", "Refunds", "planned", "Money goes back to the same card."),
            ("7", "Test with a real card", "planned", "One small order, paid and refunded."),
        ),
    )
    for number, title, status, why in (
        ("a003", "Answer customers faster", "paused", "Most questions are answered within an hour."),
        ("a004", "Sell in three countries", "planned", "Prices, taxes and texts for each country."),
        ("a005", "A shop for partners", "planned", "Partners order with their own prices."),
    ):
        goal_id = f"20260501-100000-{number}"
        paused = {"pausedAt": "2026-12-20T10:00:00Z", "pauseNote": "Starts again after the spring opening."} if status == "paused" else {}
        write_json(shop / f".legion/state/goals/{goal_id}/goal.json", work(goal_id, title, status, why, **paused))
    roadmap(
        blog,
        "20260501-100000-a002",
        "Bring readers back",
        "Old articles are easy to find.",
        [("20260501-100100-b005", "Archive", "active", "A page for every year."), ("20260501-100100-b006", "Newsletter", "planned", "One mail a month.")],
    )


def artifacts(shop: Path) -> None:
    notes = "# Notes\n\n- The shop does not see card numbers.\n- A refused card keeps the cart.\n"
    pack(shop, DRAWING_PACK, "Checkout drawing", "A card payment, step by step.", {"checkout.svg": drawing(), "notes.md": notes}, pinned=True, tags=["payment"])
    compared = {"report.md": "# Providers\n", "prices.json": "{}\n"}
    pack(shop, "20261229-100000-a002", "Providers compared", "Fees of three providers.", compared, tags=["payment", "research"])
    pack(shop, "20261226-100000-a003", "Card form tests", "Findings and their fixes.", {"report.md": "# Report\n"}, tags=["report"])
    pack(shop, "20261223-100000-a004", "Cart speed report", "Now twice as fast.", {"report.md": "# Report\n", "chart.svg": drawing()}, tags=["report"])
    milestone = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}/milestone.json"
    write_json(milestone, json.loads(milestone.read_text("utf-8")) | {"artifactIds": [DRAWING_PACK]})


def sessions(place: DashboardHome, shop: Path, blog: Path, other_process: int) -> None:
    now = time.time()
    payment = place.launch("river", "Payment page", shop)
    story = "Building the card form and the receipt mail.\nFresh eyes are checking the login fix before it goes in.\nNext come refunds. I will ask you before any real money moves."
    publish_launch(place.home, replace(payment, working=True, story_at=now - 120, story=story))
    archive = place.launch("stone", "Blog archive", blog, pid=other_process, minutes=9)
    publish_launch(place.home, replace(archive, working=False, story_at=now - 540, story="The archive page is half done.\nI am waiting for your choice of a host."))
    place.handoff(
        payment.session_id,
        "- shop: Merge pull request 612, the card form <https://example.com/shop/pull/612>",
        "  Fresh eyes found no more problems. Tests are green.",
        "  Answers: Merge it | Not yet",
        "- shop: Choose which card brands we accept",
        "  I recommend Visa and Mastercard first. The third one costs more.",
        "  Answers: Visa and Mastercard | All three",
    )
    place.handoff(
        archive.session_id,
        "- blog: Choose a host for the blog",
        "  I compared three. The second is cheaper and backs up every night.",
        "  Answers: Take the second | Tell me more",
    )
    place.run("form", "river", shop, "Build the card form", "Customers cannot pay by card yet.", minutes=12, expected=30, task_key=f"{MILESTONE}/3", launch_id=payment.launch_id)
    place.run("mail", "river", shop, "Write the receipt mail", "Customers get proof of their order.", minutes=7, expected=20, task_key=f"{MILESTONE}/4", launch_id=payment.launch_id)
    check = "Confirms that it can be merged."
    place.run("login", "river", shop, "Check the login fix", check, account="claude-a", tool="claude", mode="review", kind="check", minutes=4, launch_id=payment.launch_id)
    place.run("archive", "stone", blog, "Build the archive page", "Readers find old articles.", minutes=21, expected=40, launch_id=archive.launch_id)
    place.letter(shop, "Can I get an invoice for my company?")
    place.letters[0] = place.letters[0].model_copy(update={"source_name": "Site form", "source": None, "saved_at": now - 7200})


def limits() -> list[BrowserSubscription]:
    now = datetime.now(UTC)

    def account(name: str, tool: str, plan: str, *rows: LimitRow) -> AccountLimits:
        return AccountLimits(account=name, tool=tool, plan=plan, running=1, state="current", observed_at=time.time(), rows=list(rows))

    def row(window: str, used: int, **after: float) -> LimitRow:
        return LimitRow(window=window, used=f"{used}%", reset_at=now + timedelta(**after))

    reports = [
        account("claude-a", "claude", "max", row("5h", 82, minutes=47), row("7d", 45, days=3)),
        account("codex-a", "codex", "plus", row("5h", 12, hours=4), row("7d", 31, days=5)),
        account("copilot-a", "copilot", "pro", row("included", 58, days=11)),
    ]
    return browser_limits(reports, now, grouped=True)


@contextmanager
def served(place: DashboardHome):
    workers = [ThreadPoolExecutor(1) for _ in range(3)]
    # No question has a sent answer yet, so the page offers the answer buttons.
    answers = cast(OwnerAnswers, SimpleNamespace(sent=lambda _: {}))
    door = DashboardDoor(place.stores, place.inbox, workers[0], time.monotonic, limits_worker=workers[1], file_worker=workers[2], answers=answers)
    door.read_limits = limits  # Invented numbers: no account is asked.
    app = FastAPI()
    door.mount(app)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/dashboard"
    finally:
        server.should_exit = True
        thread.join(timeout=30)


def main() -> int:
    chrome = find_chrome()
    if chrome is None or shutil.which("node") is None:
        print("failed: Chrome and Node are required.")
        return 1
    print("Building the invented shop and taking six pictures.", flush=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    real_environment = dict(os.environ)  # For the browser; it gets its own scratch profile.
    with TemporaryDirectory(dir=SCRATCH, ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        # Keep the run away from the real Legion home.
        for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LEGION_HOME"):
            os.environ[name] = str(root / "home")
        place = DashboardHome(root)
        for name in ("River", "Stone", "Fern"):
            place.guardian(name)
        shop, blog = place.project("shop"), place.project("blog")
        goals(shop, blog)
        artifacts(shop)
        # A second live session needs a process of its own.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(900)"])
        try:
            sessions(place, shop, blog, other.pid)
            with served(place) as url:
                job = {
                    "chrome": chrome,
                    "url": url,
                    "images": str(IMAGES),
                    "profile": str(root / "chrome"),
                    "project": repo_key(shop),
                    "goal": GOAL,
                    "drawing": DRAWING_PACK,
                }
                write_json(root / "job.json", job)
                command = ["node", str(Path(__file__).with_suffix(".mjs")), str(root / "job.json")]
                code = subprocess.run(command, env=real_environment, check=False, timeout=600).returncode
        finally:
            other.kill()
            other.wait(timeout=30)
    print(f"done: six pictures in {IMAGES.relative_to(REPOSITORY).as_posix()}" if code == 0 else "failed: see the message above.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
