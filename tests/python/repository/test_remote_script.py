import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, Fence

REMOTE_SCRIPT = REPO / "remote.ps1"
DECISIONS = Path(__file__).with_name("remote_script_harness.ps1")
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 is only available on Windows")


def run_powershell(runtime: str, fence: Fence, *args: str) -> str:
    done = subprocess.run(
        [runtime, "-NoProfile", "-NonInteractive", *args],
        cwd=fence.home,
        env={**os.environ, "REMOTE_SCRIPT": str(REMOTE_SCRIPT), "PSModuleAnalysisCachePath": str(fence.home / "module-cache")},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.fixture(params=["pwsh", pytest.param("powershell", marks=WINDOWS_ONLY)])
def runtime(request: pytest.FixtureRequest, pwsh_path: Path) -> str:
    if request.param == "pwsh":
        return str(pwsh_path)
    legacy = shutil.which("powershell.exe")
    assert legacy, "Windows PowerShell 5.1 is required on Windows"
    return legacy


@pytest.mark.integration
def test_remote_script_parses(runtime: str, fence: Fence) -> None:
    command = "$errors = $null; $null = [Management.Automation.Language.Parser]::ParseFile($env:REMOTE_SCRIPT, [ref]$null, [ref]$errors); if ($errors) { $errors; exit 1 }; 'parsed'"
    assert run_powershell(runtime, fence, "-Command", command).strip() == "parsed"


@pytest.mark.integration
@pytest.mark.parametrize("scenario", ["key", "authorized_keys", "profile", "firewall", "openssh", "uninstall"])
def test_remote_decisions(scenario: str, runtime: str, fence: Fence) -> None:
    output = run_powershell(runtime, fence, "-File", str(DECISIONS), scenario)
    assert output.splitlines()[-1] == "decisions passed"
