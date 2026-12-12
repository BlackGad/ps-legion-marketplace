from types import SimpleNamespace

import pytest

import waiting


def test_eventually_returns_first_truthy_result_without_extra_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    values = iter(["", "ready", "too late"])
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=sleeps.append))

    assert waiting.eventually(lambda: next(values), "result") == "ready"
    assert len(sleeps) == 1


def test_eventually_scales_default_timeout_in_ci_and_names_condition(monkeypatch: pytest.MonkeyPatch) -> None:
    elapsed = 0.0

    def advance(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("LEGION_TEST_WAIT_FACTOR", "1.5")
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=advance))

    with pytest.raises(AssertionError, match=r"Timed out after 90s waiting for child exit"):
        waiting.eventually(lambda: False, "child exit")
    assert elapsed == 90
