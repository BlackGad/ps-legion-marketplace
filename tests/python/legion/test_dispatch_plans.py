# Member start scripts of the tool skills: request JSON in, launch plan out.

import json
import os
import subprocess
import sys
from pathlib import (
    Path,
    PurePath,
    PurePosixPath,
    PureWindowsPath,
)
from typing import Any
from uuid import UUID

import pytest
from test_tools_index import write_page_tool
from conftest import REPO

from legion.core._plugin import packaged_skills
from legion.core._settings_models import ToolDescriptor
from legion.services.runs._entry import run_layout

pytestmark = pytest.mark.integration

SKILLS = REPO / "plugins/legion/skills"
MEMBER_SCRIPTS = {
    tool: folder / member.script for tool, folder in packaged_skills(SKILLS.parent).items() if (member := ToolDescriptor.model_validate_json((folder / "tool.json").read_bytes()).member) is not None
}
SENTINEL = "LEGION_PLAN_PARENT_SENTINEL"


def refused_read(report: object) -> str:
    return f" If a read is refused, name the refused path in the report at {report}. Create a folder and enter it in two separate commands."


def run_plan(script: Path, request: object, raw: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, SENTINEL: "leaked"}
    return subprocess.run(
        [sys.executable, "-I", str(script)],
        input=raw if raw is not None else json.dumps(request),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        timeout=30,
    )


def plan(tool: str, **overrides: str | None) -> dict[str, Any]:
    request = {
        "call": "start",
        "options": {},
        "run": "/w/.legion/temp",
        "model": None,
        "resume": None,
        "writable": None,
        "readable": None,
    }
    request.update(overrides)
    result = run_plan(MEMBER_SCRIPTS[tool], request)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)


CLAUDE_TAIL = [
    "--permission-mode",
    "bypassPermissions",
    "--strict-mcp-config",
    "--output-format",
    "stream-json",
    "--verbose",
]


def test_claude_new_run():
    assert plan("claude") == {
        "args": ["-p", *CLAUDE_TAIL],
        "stdin": "brief",
        "fallback": "stdout",
    }


def test_claude_model_and_resume():
    result = plan("claude", model="sonnet", resume="s-1")
    assert result["args"] == ["-p", "--model", "sonnet", *CLAUDE_TAIL, "--resume", "s-1"]
    assert result["session"] == "s-1"
    assert plan("claude", resume="s-1")["args"] == ["-p", *CLAUDE_TAIL, "--resume", "s-1"]


CODEX_NO_LEGION = [
    "-c",
    'mcp_servers.legion.command="legion"',
    "-c",
    'mcp_servers.legion.args=["mcp"]',
    "-c",
    "mcp_servers.legion.enabled=false",
]


def test_member_plan_excludes_legion_on_start_and_resume():
    for resume in (None, "s-1"):
        assert plan("codex", resume=resume)["args"][:6] == CODEX_NO_LEGION
        args = plan("copilot", resume=resume)["args"]
        assert args.count("--disable-mcp-server") == 1
        assert args[args.index("--disable-mcp-server") + 1] == "legion"
        assert "--strict-mcp-config" in plan("claude", resume=resume)["args"]


def test_codex_new_run():
    assert plan("codex") == {
        "args": [
            *CODEX_NO_LEGION,
            "exec",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C",
            "/w/.legion/temp/repo",
            "-o",
            "/w/.legion/temp/out/report.md.last.md",
            "-",
        ],
        "stdin": "brief",
        "fallback": "last",
    }


def test_codex_model_and_resume():
    result = plan("codex", model="gpt-x", effort="high", resume="s-1")
    assert result["args"] == [
        *CODEX_NO_LEGION,
        "exec",
        "resume",
        "-m",
        "gpt-x",
        "-c",
        'model_reasoning_effort="high"',
        "--dangerously-bypass-approvals-and-sandbox",
        "-o",
        "/w/.legion/temp/out/report.md.last.md",
        "s-1",
        "-",
    ]
    assert result["session"] == "s-1"
    assert plan("codex", model="gpt-x")["args"][6:9] == ["exec", "-m", "gpt-x"]
    assert plan("codex", resume="s-1")["args"][6:9] == ["exec", "resume", "--dangerously-bypass-approvals-and-sandbox"]


def test_copilot_new_run_and_resume():
    words = "Read the staged brief at /w/.legion/temp/brief.md to the end and follow its task." + refused_read("/w/.legion/temp/out/report.md")
    tail = ["-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", "--add-dir=/w/.legion/temp", "--disable-mcp-server", "legion"]
    fresh = plan("copilot")
    session = fresh["session"]
    assert UUID(session).version == 4
    assert plan("copilot")["session"] != session
    assert fresh == {
        "args": [f"--session-id={session}", *tail],
        "stdin": "none",
        "fallback": "stdout",
        "session": session,
    }
    reopened = plan("copilot", model="m", resume=session)
    tail[1] = "This reopened session has a new task and a new staged brief. " + words
    assert reopened["args"] == [f"--resume={session}", "--model", "m", *tail]
    assert reopened["session"] == session
    assert plan("copilot", resume=session)["args"] == [f"--resume={session}", *tail]


FIXTURE_SCRIPTS = {
    tool.id: path.parent / tool.member.script
    for path in (REPO / "tests/fixtures/tools").glob("legion-*/tool.json")
    if (tool := ToolDescriptor.model_validate_json(path.read_bytes())).member is not None
}


@pytest.mark.parametrize("tool", [*MEMBER_SCRIPTS, *FIXTURE_SCRIPTS, "quill"])
def test_member_effort(tool: str, tmp_path: Path) -> None:
    if tool == "quill":
        (tmp_path / "skills").mkdir()
        script = write_page_tool(tmp_path, "Member only") / "member.py"
    else:
        script = (MEMBER_SCRIPTS | FIXTURE_SCRIPTS)[tool]
    # Reuse a session so Copilot's new UUID does not change the arguments.
    request = {"call": "start", "run": "/run", "model": None, "resume": "s-1" if tool == "copilot" else None, "member_skills": [], "options": {}, "writable": None, "readable": None}

    def arguments(**fields: str | None) -> list[str]:
        result = run_plan(script, request | fields)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["args"]

    default = arguments()
    assert arguments(effort=None) == default
    assert any("low" in word for word in arguments(effort="low") if word not in default)


def test_claude_refuses_unknown_effort() -> None:
    request = {"call": "start", "run": "/run", "model": None, "effort": "unknown", "resume": None, "options": {}}
    result = run_plan(MEMBER_SCRIPTS["claude"], request)
    assert result.returncode != 0
    assert result.stdout == ""
    assert result.stderr.splitlines() == ["Claude Code effort must be low, medium, high, xhigh or max."]


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_awkward_values_stay_one_argument(tool):
    folder = "/w x/a&b;c/ünï"
    model = "m\"o 'd;el"
    result = plan(
        tool,
        run=folder,
        model=model,
        resume="s &1",
    )
    assert model in result["args"]
    assert SENTINEL not in json.dumps(result)
    if tool == "copilot":
        assert (
            f"This reopened session has a new task and a new staged brief. Read the staged brief at {folder}/brief.md to the end and follow its task." + refused_read(f"{folder}/out/report.md")
            in result["args"]
        )
        assert f"--add-dir={folder}" in result["args"]
    if tool == "codex":
        assert "s &1" in result["args"]


@pytest.mark.parametrize("tool", [*MEMBER_SCRIPTS, "quill"])
@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        *(json.dumps({"call": "start", "run": "/", "model": None, "resume": None, "options": {}} | overrides) for overrides in ({"call": "wake"}, {"options": []})),
    ],
)
def test_bad_input_exits_with_one_stderr_line(tool: str, raw: str, tmp_path: Path) -> None:
    if tool == "quill":
        (tmp_path / "skills").mkdir()
        skill = write_page_tool(tmp_path, "Member only")
        member = ToolDescriptor.model_validate_json((skill / "tool.json").read_bytes()).member
        assert member is not None
        script = skill / member.script
    else:
        script = MEMBER_SCRIPTS[tool]
    result = run_plan(script, None, raw=raw)
    assert result.returncode != 0
    assert result.stdout == ""
    assert len(result.stderr.strip().splitlines()) == 1


def test_codex_new_run_keeps_awkward_worktree_as_one_argument():
    folder = "/w x/a&b;c/ünï"
    assert f"{folder}/repo" in plan("codex", run=folder)["args"]


@pytest.mark.parametrize("base", [PureWindowsPath("D:/Worker Home/runs"), PurePosixPath("/work/runs")])
def test_plan_uses_destination_path_flavor_for_arguments_and_fallback(base: PurePath) -> None:
    token = "a" * 32
    root = base / token
    layout = run_layout(base, token)
    codex = plan("codex", run=str(layout.directory))
    assert codex["args"][9] == str(root / "repo")
    assert codex["fallback"] == "last"
    assert codex["args"][11] == str(root / "out" / "report.md.last.md")
    copilot = plan("copilot", run=str(layout.directory))
    assert f"Read the staged brief at {root / 'brief.md'} to the end and follow its task." + refused_read(layout.report) in copilot["args"]
    assert f"--add-dir={root}" in copilot["args"]
    assert copilot["fallback"] == "stdout"


def test_container_copilot_grants_only_the_run_and_member_skill_folders() -> None:
    skills = ["/opt/legion/plugin/skills/legion-member", "/opt/legion/plugin/skills/legion-copilot"]
    request = {"call": "start", "run": "/run", "model": None, "resume": None, "options": {"mode": "Limited"}, "writable": None, "readable": None, "member_skills": skills}
    result = run_plan(MEMBER_SCRIPTS["copilot"], request)
    assert result.returncode == 0, result.stderr
    assert [arg for arg in json.loads(result.stdout)["args"] if arg.startswith("--add-dir=")] == [
        "--add-dir=/run",
        *(f"--add-dir={path}" for path in skills),
    ]
