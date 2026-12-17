import re
import tomllib

from conftest import REPO

# Every compiled package must ship a wheel for these, so installing never builds from source.
PLATFORMS = ("win_amd64", "win_arm64", "macosx", "manylinux", "musllinux")
PYTHONS = (12, 13, 14, 15)


def _wheel_names(package: dict) -> list[str]:
    return [wheel["url"].rsplit("/", 1)[-1] for wheel in package.get("wheels", [])]


def _covers_python(names: list[str], minor: int) -> bool:
    for name in names:
        for tag in re.findall(r"-cp3(\d+)-(?:abi3|cp3\d+)", name):
            if "-abi3" in name and int(tag) <= minor:
                return True
            if f"-cp3{minor}-cp3{minor}" in name:
                return True
    return False


def missing_wheels(lock_text: str) -> list[str]:
    missing = []
    for package in tomllib.loads(lock_text)["package"]:
        names = _wheel_names(package)
        compiled = [name for name in names if not name.endswith("-none-any.whl")]
        if not compiled:
            continue
        platforms = [p for p in PLATFORMS if any(p in name for name in compiled)]
        # A package that is Windows-only (pywin32) or Windows x64 only is a gap on Windows on ARM64.
        if "win_amd64" in platforms and "win_arm64" not in platforms:
            missing.append(f"{package['name']} {package['version']}: no win_arm64 wheel")
        # Binaries tagged py3-none (ruff) do not depend on the Python version.
        for minor in PYTHONS if any("-cp3" in name for name in compiled) else ():
            if not _covers_python(compiled, minor):
                missing.append(f"{package['name']} {package['version']}: no wheel for Python 3.{minor}")
    return missing


def test_locked_packages_have_wheels_for_windows_on_arm_and_new_pythons() -> None:
    assert missing_wheels((REPO / "plugins" / "legion" / "uv.lock").read_text(encoding="utf-8")) == []


def test_a_package_without_a_windows_arm_wheel_is_reported() -> None:
    lock = """
[[package]]
name = "native"
version = "1.0"
wheels = [
    { url = "https://x/native-1.0-cp39-abi3-win_amd64.whl" },
    { url = "https://x/native-1.0-cp39-abi3-manylinux_2_28_x86_64.whl" },
]
"""
    assert missing_wheels(lock) == ["native 1.0: no win_arm64 wheel"]
