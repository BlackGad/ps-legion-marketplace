from typing import Any

import pytest
from pydantic import ValidationError

from legion.services.dispatch import Request


@pytest.mark.parametrize(
    ("key", "valid"),
    [
        ("20261217-094500-c3d4/2.1", True),
        ("x/2", False),
        ("20261217-094500-c3d4/0", False),
        ("20261217-094500-c3d42", False),
        ("20261332-094500-c3d4/2", False),
    ],
)
def test_task_key_validates_milestone_and_number(key: str, valid: bool) -> None:
    inputs = {
        "id": "review",
        "repo": "repo",
        "brief": "repo/.legion/temp/brief.md",
        "report": "repo/.legion/temp/report.md",
        "account": "claude-a",
        "intent": "Review the roadmap task.",
        "commit": "HEAD",
        "task_key": key,
    }
    if valid:
        assert Request.model_validate(inputs).model_dump().get("task_key") == key
    else:
        with pytest.raises(ValidationError, match="task_key"):
            Request.model_validate(inputs)


@pytest.mark.parametrize(
    ("changes", "mode", "error"),
    [
        ({}, "review", None),
        ({"worktree": "work"}, "review", None),
        ({"worktree": "work", "commit": None}, "build", None),
        ({"commit": None}, "build", None),
        ({"repo": None, "commit": None}, "build", None),
        ({"repo": None}, None, "require repo"),
        ({"repo": None, "commit": None, "worktree": "work"}, None, "require repo"),
        ({"repo": None, "commit": None, "task_key": "20261217-094500-c3d4/2"}, None, "require repo"),
        ({"mode": "build"}, None, "Extra inputs"),
        ({"resume": "prior"}, None, "resuming a review requires worktree"),
    ],
)
def test_dispatch_checkout_inputs(changes: dict[str, Any], mode: str | None, error: str | None) -> None:
    inputs = {
        "id": "review",
        "repo": "repo",
        "brief": "repo/.legion/temp/brief.md",
        "report": "repo/.legion/temp/report.md",
        "account": "claude-a",
        "intent": "Review the latest changes.",
        "commit": "HEAD",
        **changes,
    }
    if error is None:
        assert Request.model_validate(inputs).mode == mode
    else:
        with pytest.raises(ValidationError, match=error):
            Request.model_validate(inputs)
