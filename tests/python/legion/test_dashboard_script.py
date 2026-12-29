# The browser script of the dashboard, run in Node with a stand-in page and service.
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from dashboard_home import GOAL, MILESTONE, DashboardHome
from legion.core._home import repo_key
from legion.host._dashboard_door import PAGE
from strategy_fixtures import item, write_json
from test_dashboard import browser_read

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
page.activeElement = {dataset: {}};
const made = [];
page.createElement = () => made[made.push(anything()) - 1];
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
const descriptions = () => made.filter(node => node.className === "description muted").map(node => node.textContent);
process.on("exit", () => console.log(JSON.stringify({projects: projects(), descriptions: descriptions(), status: status.textContent, stored: Object.fromEntries(stored), requests})));
"""
TAB = "legion-dashboard-tab"
RESTARTED = "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard."
KEPT = json.dumps({"key": "old-key", "by": "guardian", "selection": "project:shop"})


def opened(tmp_path: Path, *, hash: str = "", stored: str | None = None, service: int | str = 202, answer: dict | None = None) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    script = tmp_path / "page.js"
    script.write_text(STAND_IN + PAGE.split('<script nonce="{nonce}">', 1)[1].split("</script>", 1)[0], "utf-8")
    scenario = {"hash": hash, "stored": {TAB: stored} if stored else {}, "service": service, "answer": answer}
    found = subprocess.run([node, str(script), json.dumps(scenario)], capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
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
    shop = place.project("shop", "Open the spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_json(folder / "tasks/1.json", item("1", "Check refunds", "paused", goalId=GOAL, milestoneId=MILESTONE, description="Check the total.", pauseNote="Review the receipt."))
    chosen = f"project:{repo_key(shop)}"
    result = opened(tmp_path, stored=json.dumps({"key": "old-key", "by": "project", "selection": chosen}), answer=browser_read(place, repo_key(shop)))
    assert (result["status"], result["projects"]) == ("", ["shop"])
    assert all(line in result["descriptions"] for line in ("Check the total.", "Review the receipt."))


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
