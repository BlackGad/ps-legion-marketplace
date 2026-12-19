import shutil
import subprocess
import tomllib

from packaging.markers import Marker

from conftest import REPO

PYTHONS = (12, 13, 14, 15)
WINDOWS_ARM64 = {"sys_platform": "win32", "os_name": "nt", "platform_system": "Windows", "platform_machine": "ARM64"}


def _fits(wheel: str, platform: str, minor: int) -> bool:
    # Wheel names end with -<python tag>-<abi tag>-<platform tags>.whl
    python_tag, abi_tag, platforms = wheel.removesuffix(".whl").rsplit("-", 3)[1:]
    if platforms != "any" and platform not in platforms:
        return False
    if python_tag.startswith("py"):
        return True
    if not python_tag.startswith("cp3"):
        return False
    tag_minor = int(python_tag.removeprefix("cp3"))
    # An abi3 wheel runs on its own Python and every later one; other wheels on exactly one.
    return tag_minor <= minor if abi_tag.startswith("abi3") else abi_tag == f"cp3{minor}" == python_tag


def missing_arm_wheels(lock_text: str) -> list[str]:
    missing = []
    for package in tomllib.loads(lock_text)["packages"]:
        marker = Marker(package["marker"]) if "marker" in package else None
        wheels = [wheel["url"].rsplit("/", 1)[-1] for wheel in package.get("wheels", [])]
        for minor in PYTHONS:
            version = "3.12.4" if minor == 12 else f"3.{minor}.0"
            if marker and not marker.evaluate({**WINDOWS_ARM64, "python_version": f"3.{minor}", "python_full_version": version}):
                continue
            has_x64 = any(_fits(wheel, "win_amd64", minor) for wheel in wheels)
            has_arm = any(_fits(wheel, "win_arm64", minor) for wheel in wheels)
            if has_x64 and not has_arm:
                missing.append(f"{package['name']} {package['version']}: no Windows ARM64 wheel for Python 3.{minor}")
    return missing


def _lock(*wheels: str, marker: str = "") -> str:
    urls = ", ".join(f'{{ url = "https://x/{wheel}" }}' for wheel in wheels)
    condition = f'marker = "{marker}"\n' if marker else ""
    return f'[[packages]]\nname = "native"\nversion = "1.0"\nwheels = [{urls}]\n{condition}'


def test_locked_windows_x64_wheels_have_arm64_wheels_for_the_same_python() -> None:
    # The pylock export carries each dependency's markers through to its transitive packages.
    uv = shutil.which("uv")
    assert uv is not None
    command = [uv, "export", "--frozen", "--offline", "--all-extras", "--all-groups", "--no-emit-project", "--format", "pylock.toml"]
    lock = subprocess.run(command, cwd=REPO / "plugins" / "legion", capture_output=True, encoding="utf-8", timeout=30, check=True)
    assert missing_arm_wheels(lock.stdout) == []


def test_a_package_without_a_windows_arm_wheel_is_reported() -> None:
    lock = _lock("native-1.0-cp39-abi3-win_amd64.whl", "native-1.0-cp39-abi3-manylinux_2_28_x86_64.whl")
    assert len(missing_arm_wheels(lock)) == len(PYTHONS)


def test_only_python_versions_selected_on_windows_arm64_need_wheels() -> None:
    lock = _lock("native-1.0-cp39-abi3-win_amd64.whl", marker="platform_machine != 'ARM64' or sys_platform != 'win32' or python_full_version >= '3.15'")
    assert missing_arm_wheels(lock) == ["native 1.0: no Windows ARM64 wheel for Python 3.15"]


def test_an_arm_wheel_for_one_python_does_not_cover_the_others() -> None:
    lock = _lock(
        *(f"native-1.0-cp3{minor}-cp3{minor}-win_amd64.whl" for minor in PYTHONS),
        "native-1.0-cp312-cp312-win_arm64.whl",
    )
    assert missing_arm_wheels(lock) == [f"native 1.0: no Windows ARM64 wheel for Python 3.{minor}" for minor in PYTHONS[1:]]


def test_an_abi3_arm_wheel_covers_later_pythons() -> None:
    assert missing_arm_wheels(_lock("native-1.0-cp311-abi3-win_amd64.whl", "native-1.0-cp39-abi3-win_arm64.whl")) == []


def test_a_universal_wheel_covers_both() -> None:
    assert missing_arm_wheels(_lock("native-1.0-py3-none-any.whl", "native-1.0-cp312-cp312-win_amd64.whl")) == []
