# The browser script of the dashboard, run in Node with a stand-in page and service.
import json
import shutil
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest
from dashboard_home import DashboardHome, drawn_home
from legion.core._home import repo_key, settings_path
from legion.core._launch_writer import publish_launch
from legion.host._dashboard_door import PAGE
from test_dashboard import browser_read, drawn, report

# Every unknown part of the page accepts anything, so only the status line, the tab storage and the requests are real.
STAND_IN = r"""
const anything = () => new Proxy(function () {}, {
  get: (own, key) => key === Symbol.toPrimitive ? () => "" : key === Symbol.iterator ? function* () {} : key in own && key !== "name" ? own[key] : (own[key] = anything()),
  apply: () => anything(),
});
const scenario = JSON.parse(process.argv[2]);
const status = {textContent: ""}, stored = new Map(Object.entries(scenario.stored)), requests = [];
const page = anything();
const shell = anything();
shell.querySelector = () => null;
page.querySelector = selector => selector === "#status" ? status : selector === "#view" ? shell : anything();
page.querySelectorAll = () => [];
page.hidden = false;
page.activeElement = {dataset: {}, closest: () => null};
const made = [];
page.createElement = () => {
  const node = made[made.push(anything()) - 1];
  node.nextElementSibling = null;
  return node;
};
globalThis.document = page;
globalThis.window = anything();
globalThis.history = anything();
globalThis.localStorage = anything();
globalThis.sessionStorage = {getItem: key => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, value), removeItem: key => stored.delete(key)};
globalThis.location = {hash: scenario.hash, pathname: "/dashboard"};
globalThis.setTimeout = () => 0;
globalThis.fetch = async (path, options) => {
  requests.push([path, options.headers.Authorization]);
  if (scenario.service === "gone") throw new TypeError("gone");
  if (path === "/dashboard/key" && options.headers.Authorization === "Bearer fresh") return {ok: true, status: 200, json: async () => ({key: "new-key"})};
  if (scenario.answer && path.startsWith("/dashboard/view")) return {ok: true, status: 200, headers: {get: () => "1"}, json: async () => scenario.answer};
  return {ok: false, status: scenario.service, headers: {get: () => "1"}};
};
const projects = () => made.filter(node => node.className === "project").map(node => node.textContent);
const strings = name => made.map(node => node[name]).filter(value => typeof value === "string");
// The clicks follow the first drawing, in the order given.
process.once("beforeExit", () => {
  for (const id of scenario.click) made.findLast(node => node.dataset.id === id).onclick();
});
process.on("exit", () => {
  const drawn = {projects: projects(), texts: strings("textContent"), links: strings("href")};
  console.log(JSON.stringify({...drawn, status: status.textContent, stored: Object.fromEntries(stored), requests}));
});
"""
NODE = shutil.which("node")  # Found before a test hides the PATH.
TAB = "legion-dashboard-tab"
RESTARTED = "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard."
KEPT = json.dumps({"key": "old-key", "by": "guardian", "selection": "project:shop"})


def opened(tmp_path: Path, *, hash: str = "", stored: str | None = None, service: int | str = 202, answer: dict | None = None, click: tuple[str, ...] = ()) -> dict:
    if NODE is None:
        pytest.skip("Node is not installed")
    script = tmp_path / "page.js"
    script.write_text(STAND_IN + PAGE.split('<script nonce="{nonce}">', 1)[1].split("</script>", 1)[0], "utf-8")
    scenario = {"hash": hash, "stored": {TAB: stored} if stored else {}, "service": service, "answer": answer, "click": click}
    found = subprocess.run([NODE, str(script), json.dumps(scenario)], capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert not found.returncode, found.stderr[-1500:]
    return json.loads(found.stdout)


@pytest.mark.integration
def test_a_reloaded_tab_reads_again_with_its_own_key_and_choice(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT)
    assert ["/dashboard/view?project=shop", "Bearer old-key"] in result["requests"]
    assert json.loads(result["stored"][TAB]) == json.loads(KEPT)


@pytest.mark.integration
def test_an_opening_code_wins_over_the_kept_key(tmp_path: Path) -> None:
    result = opened(tmp_path, hash="#code=fresh&by=project", stored=KEPT)
    assert result["requests"][0] == ["/dashboard/key", "Bearer fresh"]
    assert "Bearer old-key" not in [bearer for _, bearer in result["requests"]]
    assert json.loads(result["stored"][TAB]) == {"key": "new-key", "by": "project", "selection": "all"}


@pytest.mark.integration
def test_a_refused_key_is_dropped_and_explained(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service=403)
    assert result["status"] == RESTARTED
    assert result["stored"] == {}


@pytest.mark.integration
def test_a_silent_service_keeps_the_key_and_says_what_to_do(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service="gone")
    assert result["status"] == "Read failed. The dashboard is not up to date. If Legion was restarted, open Dashboard in Legion or run legion dashboard."
    assert TAB in result["stored"]


@pytest.mark.integration
def test_a_reload_draws_the_chosen_project(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Open the spring shop")
    chosen = f"project:{repo_key(shop)}"
    result = opened(tmp_path, stored=json.dumps({"key": "old-key", "by": "project", "selection": chosen}), answer=browser_read(place, repo_key(shop)))
    assert (result["status"], result["projects"]) == ("", ["shop"])


@pytest.mark.integration
@pytest.mark.parametrize("code", ["expired", ""])
def test_a_refused_opening_code_drops_the_earlier_choice(tmp_path: Path, code: str) -> None:
    result = opened(tmp_path, hash=f"#code={code}&by=project", stored=KEPT, service=403)
    assert [path for path, _ in result["requests"]] == ["/dashboard/key"]
    assert result["stored"] == {}
    assert result["status"] == "Run legion dashboard again."


@pytest.mark.integration
def test_a_missing_project_is_forgotten_at_once(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service=404)
    assert json.loads(result["stored"][TAB])["selection"] == "all"


@pytest.mark.integration
def test_a_new_tab_has_no_key(tmp_path: Path) -> None:
    result = opened(tmp_path)
    assert result["requests"] == []
    assert result["status"] == "Run legion dashboard again."


@pytest.mark.integration
def test_the_browser_and_the_terminal_show_the_same_awkward_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    session = place.chat("river", "Payment page", shop, minutes=90)
    place.handoff(
        session.id,
        "- shop: <img src=x onerror=alert(1)> **merge** it <https://example.com/pull/1>",
        "  Red \x1b[31m text \u202e and <script>alert(2)</script>.",
        "  Signed: https://example.com/a?sig=secret",
        "- Rent a host [here](javascript:alert(3)) <https://user:secret@example.com/>",
        "- Open other:<ftp://example.org>//example.org",
    )
    old = place.chat("river", "Old", shop, minutes=20000)
    place.handoff(old.id, "- shop: An old question <https://example.com/old>", days=8)
    reading = browser_read(place)
    needs = reading["data"]["needs"]
    result = opened(Path(place.root), stored=json.dumps({"key": "k", "by": "project", "selection": "all"}), answer=reading, click=(f"need:{needs[0]['id']}",))
    printed = drawn(report(place), 200)

    assert "secret" not in json.dumps(reading) + printed + " ".join(result["texts"])
    assert "\x1b" not in printed
    for need in needs[:2]:
        assert need["text"] in result["texts"]
        assert need["text"] in printed
    assert needs[0]["details"] == "Red \\x1b[31m text \\u202e and <script>alert(2)</script>.\nSigned: [link removed]"
    assert needs[0]["details"] in result["texts"]
    assert result["links"] == ["https://example.com/pull/1"]
    assert {"4 need you", "3 need you", "1 older line"} & set(result["texts"])
    assert result["status"] == ""


@pytest.mark.integration
def test_the_browser_link_of_a_markdown_like_line_is_the_checked_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    session = place.chat("river", "Payment page")
    place.handoff(session.id, "- Read https://one.example/[go](https://two.example)", "- [https://one.example](https://two.example)")
    reading = browser_read(place)

    result = opened(Path(place.root), stored=json.dumps({"key": "k", "by": "project", "selection": "all"}), answer=reading, click=("needs",))

    assert result["links"] == ["https://one.example/[go](https://two.example)", "https://two.example"]
    assert "https://one.example/go" not in " ".join(result["texts"])
    assert "https://one.example" not in result["texts"]


@pytest.mark.integration
def test_the_browser_draws_each_page_and_its_older_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    old = place.chat("river", "Old", tmp_path / "shop", minutes=20000)
    place.handoff(old.id, "- shop: An old question <https://example.com/old>", days=8)
    reading = browser_read(place)
    for selection in ("all", "guardian:river", f"project:{repo_key(tmp_path / 'shop')}"):
        result = opened(Path(place.root), stored=json.dumps({"key": "k", "by": "project", "selection": selection}), answer=reading, click=("older",))
        assert result["status"] == ""
        assert "An old question" in result["texts"]
        assert result["links"] == ["https://example.com/old"]
        assert "Merge pull request 612" in result["texts"]
        if selection == "all":
            assert "Quiet · garden, Fern, Moss" in result["texts"]


@pytest.mark.integration
def test_the_browser_draws_now_as_story_windows_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    launch = place.launch("river", "Requests", shop)
    settings_path(place.home).parent.mkdir(parents=True, exist_ok=True)
    settings_path(place.home).write_text('{"schemaVersion": 1, "agents": [], "guardian_story": true}', "utf-8")
    publish_launch(place.home, replace(launch, story_on=True, story="First.\nSecond.", story_at=time.time(), working=False))
    place.run("cards-1", "river", shop, "Test cards")

    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{repo_key(shop)}"}), answer=browser_read(place, repo_key(shop)))

    texts = result["texts"]
    assert result["status"] == ""
    assert texts.index("Story · ") < texts.index("First.\nSecond.") < texts.index("Requests") < texts.index("Free") < texts.index("Test cards")
