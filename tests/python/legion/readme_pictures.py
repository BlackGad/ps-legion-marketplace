# Make the dashboard pictures of the README and guide again, from an invented shop:
#   uv run --project plugins/legion --frozen --extra host --group dev python tests/python/legion/readme_pictures.py
# It needs Node and Chrome. The texts beside the pictures are in README.md and docs/dashboard.md.
import hashlib
import io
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
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import cast

import uvicorn
from dashboard_home import GOAL, MILESTONE, DashboardHome
from dashboard_pictures import find_chrome
from fastapi import FastAPI
from legion.core._files import read_text, write_text
from legion.core._home import repo_key
from legion.core._launch_writer import publish_launch
from legion.host._dashboard_door import DashboardDoor
from legion.reports._limits_view import BrowserSubscription, browser_limits
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from legion.services.post.letters import (
    Attachment,
    Envelope,
    InboxRow,
    Letter,
    Mailbox,
    Manifest,
    OwnerAnswers,
    OwnerInbox,
    Part,
    PostError,
)
from strategy_fixtures import item, write_json

REPOSITORY = Path(__file__).resolve().parents[3]
IMAGES = REPOSITORY / "docs/images"
SCRATCH = REPOSITORY / ".legion/temp/readme-pictures"
DRAWING_PACK = "20261231-100000-a001"
PROVIDERS_PACK = "20261229-100000-a002"
SPEED_PACK = "20261223-100000-a004"
OPEN_LETTER = "00000000000000000000000000000002"
# The limits picture shows clock times, so its clock stands still, in local time and in the past.
LIMITS_NOW = datetime(2026, 12, 1, 16, 45).astimezone()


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
        write_text(folder / name, text)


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


def goals(shop: Path) -> None:
    roadmap(
        shop,
        GOAL,
        "Open the spring shop",
        "Pay online in March",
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
        ("a004", "Sell in three countries", "planned", "Local prices and taxes"),
        ("a005", "A shop for partners", "planned", "Partner prices"),
    ):
        goal_id = f"20260501-100000-{number}"
        paused = {"pausedAt": "2026-12-20T10:00:00Z", "pauseNote": "Back after launch"} if status == "paused" else {}
        write_json(shop / f".legion/state/goals/{goal_id}/goal.json", work(goal_id, title, status, why, **paused))


def artifacts(shop: Path) -> None:
    notes = "# Notes\n\n- The shop does not see card numbers.\n- A refused card keeps the cart.\n"
    pack(shop, DRAWING_PACK, "Checkout drawing", "A card payment, step by step.", {"checkout.svg": drawing(), "notes.md": notes}, pinned=True, tags=["payment"])
    compared = {"report.md": "# Providers\n", "prices.json": "{}\n"}
    pack(shop, PROVIDERS_PACK, "Providers compared", "Fees of three providers.", compared, tags=["payment", "research"])
    pack(shop, "20261226-100000-a003", "Card form tests", "Findings and their fixes.", {"report.md": "# Report\n"}, tags=["report"])
    pack(shop, SPEED_PACK, "Cart speed report", "Now twice as fast.", {"report.md": "# Report\n", "chart.svg": drawing()}, tags=["report"])
    milestone = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}/milestone.json"
    write_json(milestone, json.loads(read_text(milestone)) | {"artifactIds": [DRAWING_PACK]})


def backlog(shop: Path) -> str:
    now = datetime.now(UTC)
    folder = shop / ".legion/state/backlog"
    entries = (
        (2, "c001", "Offer gift cards", "owner", "Wait until card payments are live.", [PROVIDERS_PACK]),
        (12, "c002", "Customer wish lists", "owner", "Nice to have after the spring launch.", []),
        (20, "c003", "Export orders to CSV", "guardian", "Needed before monthly accounting.", []),
    )
    first_id = ""
    for days, suffix, title, origin, reason, artifact_ids in entries:
        identifier = f"{(now - timedelta(days=days)):%Y%m%d-%H%M%S}-{suffix}"
        if not first_id:
            first_id = identifier
        item: dict[str, object] = {"id": identifier, "title": title, "status": "open", "origin": origin, "reason": reason, "revision": 1}
        if artifact_ids:
            item["artifactIds"] = artifact_ids
        write_json(folder / f"{identifier}.json", item)
    words = "Customers ask for gift cards every spring. Let them pick a fixed amount and send a code by email.\n"
    write_text(folder / f"{first_id}.md", f"> {words}")
    return first_id


def documents(shop: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    base = [git, "-C", str(shop), "-c", "core.autocrlf=false", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    subprocess.run([*base, "init", "-q"], check=True)
    files = {
        "README.md": "# Spring Shop\n\nOnline shop for seasonal goods.\n",
        "docs/checkout.md": (
            "# Checkout flow\n\n"
            "Customers review the cart, enter a card on the provider's hosted form, and receive a receipt email within one minute.\n\n"
            "## Rules\n\n"
            "- Card numbers stay with the payment provider.\n"
            "- A refused card keeps the cart intact.\n"
            "- Refunds return to the original card.\n"
        ),
        "docs/shipping.md": "# Shipping\n\nParcels leave within one business day with a tracking link.\n",
        "docs/guides/returns.md": "# Returns\n\nCustomers can return unopened items within 30 days.\n",
    }
    for name, content in files.items():
        write_text(shop / name, content)
    subprocess.run([*base, "add", "--", *files], check=True)
    subprocess.run([*base, "commit", "-qm", "Add shop docs"], check=True)


def history(shop: Path) -> str:
    now = datetime.now(UTC)
    folder = shop / ".legion/state/history"
    today_stamp = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    yesterday_stamp = (now - timedelta(days=1, hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    older_stamp = (now - timedelta(days=3, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cart_file = f"{(now - timedelta(hours=2)):%Y%m%d-%H%M}-milestone-cart.md"
    entries = {
        cart_file: (
            "---\n"
            "legion-history: 1\n"
            'kind: "milestone"\n'
            'id: "20260501-100100-b00a"\n'
            'title: "Cart"\n'
            'outcome: "done"\n'
            f'closed: "{today_stamp}"\n'
            f'finished: "{today_stamp}"\n'
            'result: "Customers add, update and remove items; totals match tax rules."\n'
            f'artifactIds: ["{SPEED_PACK}"]\n'
            "---\n\n"
            "# Cart\n\n"
            "## Owner's words\n\n"
            "> Customers collect what they want and see the total with tax and shipping.\n\n"
            "## Inside\n\n"
            "#### Task 1: Add and remove items\n\n"
            "Outcome: done\n\n"
            "#### Task 2: Keep the cart between visits\n\n"
            "Outcome: done\n\n"
            "#### Task 3: Calculate tax and shipping\n\n"
            "Outcome: done\n"
        ),
        f"{(now - timedelta(days=1, hours=3)):%Y%m%d-%H%M}-milestone-catalogue.md": (
            "---\n"
            "legion-history: 1\n"
            'kind: "milestone"\n'
            'id: "20260501-100100-b000"\n'
            'title: "Catalogue"\n'
            'outcome: "done"\n'
            f'closed: "{yesterday_stamp}"\n'
            f'finished: "{yesterday_stamp}"\n'
            'result: "Every product shows its price, photo and stock status."\n'
            "---\n"
        ),
        f"{(now - timedelta(days=3, hours=1)):%Y%m%d-%H%M}-backlog-bank-transfer.md": (
            "---\n"
            "legion-history: 1\n"
            'kind: "backlog"\n'
            'id: "20260420-100000-c000"\n'
            'title: "Guest checkout by bank transfer"\n'
            'outcome: "dropped"\n'
            f'closed: "{older_stamp}"\n'
            'reason: "Replaced by card payments for the spring launch."\n'
            "---\n"
        ),
    }
    for name, content in entries.items():
        write_text(folder / name, content)
    return cart_file


class ShopInbox:
    def __init__(self, rows: list[InboxRow], letters: dict[str, Letter], attachments: dict[tuple[str, str], tuple[Part, bytes]]) -> None:
        self.rows = rows
        self.letters = letters
        self.attachments = attachments

    def dashboard_count(self) -> int:
        return len(self.rows)

    def dashboard_rows(self) -> tuple[list[InboxRow], list[str]]:
        return self.rows, []

    def letter(self, letter_id: str) -> Letter:
        if letter_id not in self.letters:
            raise PostError("Letter not found", code="missing")
        return self.letters[letter_id]

    def attachment(self, letter_id: str, part_id: str) -> Attachment:
        if (letter_id, part_id) not in self.attachments:
            raise PostError("File not found", code="missing")
        part, payload = self.attachments[(letter_id, part_id)]
        return Attachment(part=part, stream=io.BytesIO(payload), path=Path(part.display_name))


def make_inbox(place: DashboardHome, shop: Path, now: float) -> ShopInbox:
    receipt_bytes = b"# Order receipt\n\n- Order number and date\n- Items, subtotal, tax and shipping on separate lines\n- Card brand and last four digits\n"
    receipt_part = Part(
        part_id="1",
        display_name="receipt-layout.md",
        size=len(receipt_bytes),
        type="text/markdown",
        digest=hashlib.sha256(receipt_bytes).hexdigest(),
    )
    first = place.letters[0]
    taken = InboxRow(
        letter_id=OPEN_LETTER,
        source=Mailbox(guardian="stone"),
        destination=Mailbox(repository=shop, guardian="river"),
        first_line="Receipt layout for spring orders",
        saved_at=now - 2700,
        state="taken",
        taken_guardian="river",
        taken_at=now - 1800,
        done_at=None,
        note=None,
        revision="1" * 16,
        reason="",
    )
    done = InboxRow(
        letter_id="00000000000000000000000000000003",
        source=Mailbox(guardian="fern"),
        destination=Mailbox(repository=shop),
        first_line="Welcome mail copy approved",
        saved_at=now - 86400,
        state="done",
        taken_guardian="river",
        taken_at=now - 82800,
        done_at=now - 43200,
        note=None,
        revision="2" * 16,
        reason="",
    )
    rows = [taken, first, done]

    def full(row: InboxRow, sequence: int, text: str, parts: list[Part]) -> Letter:
        envelope = Envelope(
            letter_id=row.letter_id,
            source=row.source,
            destination=row.destination,
            first_line=row.first_line,
            saved_at=row.saved_at,
            source_name=row.source_name,
            state=row.state,
            taken_guardian=row.taken_guardian,
            taken_at=row.taken_at,
            done_at=row.done_at,
            note=row.note,
            sequence=sequence,
            source_session="session-1",
            message_id=f"msg-{sequence}",
            reply_to=None,
            reply_session=None,
            taken_session=None,
            taken_conversation=None,
        )
        return Letter(envelope=envelope, manifest=Manifest(text=text, parts=parts))

    letters = {
        first.letter_id: full(first, 1, "Can I get an invoice for my company?\n\nWe ordered three bundles for our studio.", []),
        taken.letter_id: full(
            taken,
            2,
            "Receipt layout for spring orders\n\nPlease check the attached layout before we turn on card payments. Tax and shipping should appear on separate lines.",
            [receipt_part],
        ),
        done.letter_id: full(done, 3, "Welcome mail copy approved\n\nReady to use after the spring launch.", []),
    }
    return ShopInbox(rows, letters, {(OPEN_LETTER, "1"): (receipt_part, receipt_bytes)})


def sessions(place: DashboardHome, shop: Path, blog: Path, other_process: int) -> None:
    now = time.time()
    payment = place.launch("river", "Payment page", shop)
    story = "Building the card form and the receipt mail.\nFresh eyes are checking the login fix before it goes in.\nNext come refunds. I will ask you before any real money moves."
    publish_launch(place.home, replace(payment, working=True, story_at=now - 120, story=story))
    archive = place.launch("stone", "Blog archive", blog, pid=other_process, minutes=9)
    publish_launch(place.home, replace(archive, working=False, story_at=now - 540, story="The archive page is half done.\nI am waiting for your choice of a host."))
    place.handoff(
        payment.session_id,
        "- shop: Merge pull request 612, price totals <https://example.com/shop/pull/612>",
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
    place.letters[0] = place.letters[0].model_copy(update={"source_name": "Site form", "source": None, "saved_at": now - 7200, "reason": "Waiting 2 hours"})


def limits() -> list[BrowserSubscription]:
    now = LIMITS_NOW

    def account(name: str, tool: str, plan: str, *rows: LimitRow) -> AccountLimits:
        return AccountLimits(account=name, tool=tool, plan=plan, running=1, state="current", observed_at=now.timestamp(), rows=list(rows))

    def row(window: str, used: int, **after: float) -> LimitRow:
        return LimitRow(window=window, used=f"{used}%", reset_at=now + timedelta(**after))

    reports = [
        account("claude-a", "claude", "max", row("5h", 82, minutes=47), row("7d", 45, days=3)),
        account("codex-a", "codex", "plus", row("5h", 12, hours=4), row("7d", 31, days=5)),
        account("copilot-a", "copilot", "pro", row("included", 58, days=11)),
    ]
    return browser_limits(reports, now, grouped=True)


@contextmanager
def served(place: DashboardHome, shop_inbox: ShopInbox):
    workers = [ThreadPoolExecutor(1) for _ in range(4)]
    # No question has a sent answer yet, so the page offers the answer buttons.
    answers = cast(OwnerAnswers, SimpleNamespace(sent=lambda _: {}))
    inbox = cast(OwnerInbox, shop_inbox)
    door = DashboardDoor(
        place.stores,
        place.inbox,
        workers[0],
        time.monotonic,
        limits_worker=workers[1],
        file_worker=workers[2],
        post_worker=workers[3],
        inbox=lambda: inbox,
        answers=answers,
    )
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
    print("Building the invented shop and taking eleven pictures.", flush=True)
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
        goals(shop)
        artifacts(shop)
        backlog_id = backlog(shop)
        documents(shop)
        history_file = history(shop)
        # A second live session needs a process of its own.
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(900)"])
        try:
            sessions(place, shop, blog, other.pid)
            shop_inbox = make_inbox(place, shop, time.time())
            with served(place, shop_inbox) as url:
                job = {
                    "chrome": chrome,
                    "url": url,
                    "images": str(IMAGES),
                    "profile": str(root / "chrome"),
                    "project": repo_key(shop),
                    "goal": GOAL,
                    "drawing": DRAWING_PACK,
                    "letter": OPEN_LETTER,
                    "backlog": backlog_id,
                    "history": history_file,
                    "limitsNow": int(LIMITS_NOW.timestamp() * 1000),
                }
                write_json(root / "job.json", job)
                command = ["node", str(Path(__file__).with_suffix(".mjs")), str(root / "job.json")]
                code = subprocess.run(command, env=real_environment, check=False, timeout=600).returncode
        finally:
            other.kill()
            other.wait(timeout=30)
    print(f"done: eleven pictures in {IMAGES.relative_to(REPOSITORY).as_posix()}" if code == 0 else "failed: see the message above.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
