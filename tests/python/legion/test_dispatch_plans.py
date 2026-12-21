# Plan scripts of the tool skills: request JSON in, argument list out.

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
from conftest import REPO

from legion.services.lifecycle._catalog import load_catalog
from legion.services.runs._entry import run_layout

pytestmark = pytest.mark.integration

SKILLS = REPO / "plugins/legion/skills"
TOOLS = [tool.id for tool in load_catalog(REPO, "release").tools]
SENTINEL = "LEGION_PLAN_PARENT_SENTINEL"


def refused_read(report: object) -> str:
    return f" If a read is refused, name the refused path in the report at {report}."


def run_plan(tool: str, request: object, raw: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, SENTINEL: "leaked"}
    return subprocess.run(
        [sys.executable, "-I", str(SKILLS / f"legion-{tool}" / "plan.py")],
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
        "brief": "/w/.legion/temp/brief.md",
        "report": "/w/.legion/temp/report.md",
        "worktree": "/w",
        "run": "/w/.legion/temp",
        "model": None,
        "resume": None,
    }
    request.update(overrides)
    result = run_plan(tool, request)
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
        "fallback": "/w/.legion/temp/report.md.stdout.md",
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
            "/w",
            "-o",
            "/w/.legion/temp/report.md.last.md",
            "-",
        ],
        "stdin": "brief",
        "fallback": "/w/.legion/temp/report.md.last.md",
    }


def test_codex_model_and_resume():
    result = plan("codex", model="gpt-x", resume="s-1")
    assert result["args"] == [
        *CODEX_NO_LEGION,
        "exec",
        "resume",
        "-m",
        "gpt-x",
        "--dangerously-bypass-approvals-and-sandbox",
        "-o",
        "/w/.legion/temp/report.md.last.md",
        "s-1",
        "-",
    ]
    assert result["session"] == "s-1"
    assert plan("codex", model="gpt-x")["args"][6:9] == ["exec", "-m", "gpt-x"]
    assert plan("codex", resume="s-1")["args"][6:9] == ["exec", "resume", "--dangerously-bypass-approvals-and-sandbox"]


@pytest.mark.parametrize("attached", [False, True])
def test_agy_literal_grants(tmp_path: Path, attached: bool) -> None:
    layout = run_layout(tmp_path / "review files ü", "a" * 32)
    brief, repo = str(layout.brief), str(layout.repo)
    paths = {"brief": brief, "worktree": repo, "report": str(layout.report), "run": str(layout.directory)}
    grants = [f"read_file({brief})", f"read_file({repo})"]
    if attached:
        paths["inbox"] = str(layout.inbox)
        grants.append(f"read_file({layout.inbox})")
    result = plan("agy", mode="review", model="gemini-4-carbon-low" if attached else None, **paths)
    args = result["args"]
    assert result == {"args": args, "stdin": "none", "fallback": str(layout.report)}
    assert args[:8] == [
        "-p",
        f"Read {brief} and review {repo} as instructed. Return only the Markdown report.",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        "30m",
        "--settings",
    ]
    assert args[9:] == (["--model", "gemini-4-carbon-low"] if attached else [])
    assert json.loads(args[8]) == {
        "agentMode": "",
        "toolPermission": "request-review",
        "modelProvider": "",
        "useG1Credits": False,
        "allowNonWorkspaceAccess": False,
        "permissions": {"allow": grants, "ask": [], "deny": ["write_file(*)", "command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"]},
    }


@pytest.mark.parametrize("bad", ["*", "a?b", "[ab]", "{a,b}", "a)b", "a(b", "a\nb", "..", "relative"])
def test_agy_refuses_ambiguous_grants(tmp_path: Path, bad: str) -> None:
    root = Path(bad) if bad == "relative" else tmp_path / bad
    data = {"mode": "review", "run": str(root), "brief": str(root / "brief.md"), "worktree": str(root / "repo"), "report": str(root / "out/report.md"), "model": None, "resume": None}
    result = run_plan("agy", data)
    assert result.returncode
    assert not result.stdout
    assert "literal" in result.stderr


def test_copilot_new_run_and_resume():
    words = "Read the staged brief at /w/.legion/temp/brief.md to the end and follow its task." + refused_read("/w/.legion/temp/report.md")
    tail = ["-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", "--add-dir=/w/.legion/temp", "--disable-mcp-server", "legion"]
    fresh = plan("copilot")
    session = fresh["session"]
    assert UUID(session).version == 4
    assert plan("copilot")["session"] != session
    assert fresh == {
        "args": [f"--session-id={session}", *tail],
        "stdin": "none",
        "fallback": "/w/.legion/temp/report.md.stdout.md",
        "session": session,
    }
    reopened = plan("copilot", model="m", resume=session)
    tail[1] = "This reopened session has a new task and a new staged brief. " + words
    assert reopened["args"] == [f"--resume={session}", "--model", "m", *tail]
    assert reopened["session"] == session
    assert plan("copilot", resume=session)["args"] == [f"--resume={session}", *tail]


@pytest.mark.parametrize("tool", TOOLS)
def test_awkward_values_stay_one_argument(tool):
    folder = "/w x/a&b;c/ünï"
    model = "m\"o 'd;el"
    result = plan(
        tool,
        brief=f"{folder}/brief file.md",
        report=f"{folder}/report file.md",
        worktree=folder,
        run=folder,
        model=model,
        resume="s &1",
    )
    assert model in result["args"]
    assert result["fallback"].startswith(f"{folder}/report file.md.")
    assert SENTINEL not in json.dumps(result)
    if tool == "copilot":
        assert (
            f"This reopened session has a new task and a new staged brief. Read the staged brief at {folder}/brief file.md to the end and follow its task." + refused_read(f"{folder}/report file.md")
            in result["args"]
        )
        assert f"--add-dir={folder}" in result["args"]
    if tool == "codex":
        assert "s &1" in result["args"]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": 5, "resume": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": "", "resume": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/"}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "resume": None}),
    ],
)
def test_bad_input_exits_with_one_stderr_line(tool, raw):
    result = run_plan(tool, None, raw=raw)
    assert result.returncode != 0
    assert result.stdout == ""
    assert len(result.stderr.strip().splitlines()) == 1


def test_codex_new_run_keeps_awkward_worktree_as_one_argument():
    folder = "/w x/a&b;c/ünï"
    assert folder in plan("codex", worktree=folder)["args"]


@pytest.mark.parametrize("base", [PureWindowsPath("D:/Worker Home/runs"), PurePosixPath("/work/runs")])
def test_plan_uses_destination_path_flavor_for_arguments_and_fallback(base: PurePath) -> None:
    token = "a" * 32
    root = base / token
    layout = run_layout(base, token)
    paths = {"brief": str(layout.brief), "report": str(layout.report), "worktree": str(layout.repo), "run": str(layout.directory)}
    codex = plan("codex", **paths)
    assert codex["args"][9] == str(root / "repo")
    assert codex["fallback"] == str(root / "out" / "report.md.last.md")
    copilot = plan("copilot", **paths)
    assert f"Read the staged brief at {root / 'brief.md'} to the end and follow its task." + refused_read(layout.report) in copilot["args"]
    assert f"--add-dir={root}" in copilot["args"]
    assert copilot["fallback"] == str(root / "out" / "report.md.stdout.md")


def test_container_copilot_grants_only_the_run_and_member_skill_folders() -> None:
    skills = ["/opt/legion/plugin/skills/legion-member", "/opt/legion/plugin/skills/legion-copilot"]
    request = {"brief": "/run/brief.md", "report": "/run/out/report.md", "worktree": "/run/repo", "run": "/run", "model": None, "resume": None, "member_skills": skills}
    result = run_plan("copilot", request)
    assert result.returncode == 0, result.stderr
    assert [arg for arg in json.loads(result.stdout)["args"] if arg.startswith("--add-dir=")] == [
        "--add-dir=/run",
        *(f"--add-dir={path}" for path in skills),
    ]


def test_copilot_needs_the_run_folder_and_other_plans_ignore_it() -> None:
    request = {"brief": "/b", "report": "/r", "worktree": "/w", "model": None, "resume": None}
    assert run_plan("copilot", request).returncode != 0
    assert run_plan("claude", request).returncode == 0
    assert run_plan("codex", request).returncode == 0
    assert all("/run" not in " ".join(plan(tool, run="/run")["args"]) for tool in ("claude", "codex"))
