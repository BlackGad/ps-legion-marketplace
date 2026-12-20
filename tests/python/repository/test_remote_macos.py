import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, Fence
from remote_shell_harness import KEY, SH, run_remote

pytestmark = [pytest.mark.integration, pytest.mark.skipif(SH is None or sys.platform == "win32", reason="requires a POSIX terminal")]

WORKER_UUID = "12345678-1234-1234-1234-123456789ABC"
FAKE = """#!/bin/sh
case ${0##*/} in
    uname) test "$*" = -s && printf 'Darwin\\n' ;;
    id)
        case "$*" in
            -u) if [ "${FAKE_WORKER:-0}" = 1 ]; then printf '502\\n'; else printf '0\\n'; fi ;;
            '-u legion') test -f "$FAKE_ROOT/user" && printf '502\\n' ;;
            '-Gn legion') printf '%s\\n' "${FAKE_GROUPS:-staff}" ;;
            *) exit 2 ;;
        esac ;;
    dscl)
        case "$*" in
            '. -list /Users UniqueID')
                printf 'root 0\\nadmin 501\\n'
                if [ -f "$FAKE_ROOT/user" ]; then printf 'legion 502\\n'; fi ;;
            '. -list /Groups')
                printf 'admin\\n'
                if [ -f "$FAKE_ROOT/allowlist" ]; then printf 'com.apple.access_ssh\\n'; fi ;;
            '. -read /Groups/admin') printf 'GroupMembership: root admin\\n' ;;
            '. -read /Users/legion GeneratedUID')
                test -f "$FAKE_ROOT/user" && printf 'GeneratedUID: %s\\n' "$(cat "$FAKE_ROOT/user")" ;;
            '. -read /Users/legion NFSHomeDirectory UserShell')
                test -f "$FAKE_ROOT/user" && printf 'NFSHomeDirectory: %s/Users/legion\\nUserShell: /bin/zsh\\n' "$FAKE_ROOT" ;;
            '. -read /Groups/com.apple.access_ssh')
                printf 'GroupMembership: old-user'
                if [ -f "$FAKE_ROOT/member" ]; then printf ' legion'; fi
                printf '\\n' ;;
            *) exit 2 ;;
        esac ;;
    dsimport)
        test "$2 $3" = '/Local/Default I' || exit 2
        test ! -e "$FAKE_ROOT/user" || exit 2
        IFS= read -r header < "$1"
        case "$header" in *'dsAttrTypeStandard:GeneratedUID dsAttrTypeStandard:Password') ;; *) exit 2 ;; esac
        details=$(tail -n 1 "$1")
        test "$details" = "legion:Legion worker:502:20:$FAKE_ROOT/Users/legion:/bin/zsh:$FAKE_UUID:*" || exit 2
        printf 'dsimport\\n' >> "$FAKE_ROOT/actions"
        printf '%s\\n' "$FAKE_UUID" > "$FAKE_ROOT/user" ;;
    uuidgen) printf '%s\\n' "$FAKE_UUID" ;;
    createhomedir)
        test "$*" = '-c -u legion' && test -f "$FAKE_ROOT/user" || exit 2
        printf 'createhomedir\\n' >> "$FAKE_ROOT/actions"
        mkdir "$FAKE_ROOT/Users/legion" ;;
    sudo)
        test "$1 $2 $3 $4 $5" = '-H -u legion -- /bin/sh' || exit 2
        shift 5
        FAKE_WORKER=1 exec sh "$@" ;;
    mkdir|mktemp)
        if [ "${FAKE_WORKER:-0}" = 1 ]; then
            printf '%s %s\n' "${0##*/}" "$(umask)" >> "$FAKE_ROOT/key-modes"
        fi
        case ${0##*/} in
            mkdir) exec "$FAKE_MKDIR" "$@" ;;
            mktemp) exec "$FAKE_MKTEMP" "$@" ;;
        esac ;;
    stat)
        test "$1" = '-f' || exit 2
        case "$2" in
            '%u:%Lp') test -d "$3" && printf '0:700\\n' ;;
            '%u') test "$FAKE_WORKER" = 1 && printf '502\\n' ;;
            '%l') test "$FAKE_WORKER" = 1 && printf '1\\n' ;;
            '%Lp')
                test "$FAKE_WORKER" = 1 || exit 2
                case "$3" in */authorized_keys) printf '600\\n';; *) printf '700\\n';; esac ;;
            *) exit 2 ;;
        esac ;;
    xcode-select) test "$*" = -p && test "${FAKE_NO_GIT:-0}" = 0 ;;
    xcrun) test "$*" = '--find git' && printf '/Developer/usr/bin/git\\n' ;;
    systemsetup)
        case "$*" in
            -getremotelogin)
                if [ -f "$FAKE_ROOT/ssh-on" ]; then printf 'Remote Login: On\\n'; else printf 'Remote Login: Off\\n'; fi ;;
            '-setremotelogin on')
                printf 'systemsetup on\\n' >> "$FAKE_ROOT/actions"
                # systemsetup may print a privacy denial even when its exit status is zero.
                if [ "${FAKE_PRIVACY:-0}" = 1 ]; then printf 'raw privacy error\\n' >&2; else touch "$FAKE_ROOT/ssh-on"; fi ;;
            *) exit 2 ;;
        esac ;;
    dseditgroup)
        test -f "$FAKE_ROOT/allowlist" || exit 2
        case "$*" in
            '-o checkmember -n /Local/Default -m legion com.apple.access_ssh')
                if [ -f "$FAKE_ROOT/member" ]; then printf 'yes legion is a member\\n'; else printf 'no legion is NOT a member\\n'; fi ;;
            '-o edit -n /Local/Default -a legion -t user com.apple.access_ssh')
                printf 'grant ssh\\n' >> "$FAKE_ROOT/actions"; touch "$FAKE_ROOT/member" ;;
            '-o edit -n /Local/Default -d legion -t user com.apple.access_ssh')
                printf 'revoke ssh\\n' >> "$FAKE_ROOT/actions"; rm "$FAKE_ROOT/member" ;;
            *) exit 2 ;;
        esac ;;
    sysadminctl)
        test "$*" = '-deleteUser legion' || exit 2
        printf 'sysadminctl -deleteUser legion\\n' >> "$FAKE_ROOT/actions"
        rm -rf "$FAKE_ROOT/Users/legion" "$FAKE_ROOT/user" ;;
    ps)
        printf 'UID RUID STAT\\n'
        if [ "${FAKE_BUSY:-0}" = 1 ]; then printf '502 0 S\\n'; fi ;;
    ssh-keygen)
        case "$*" in
            '-A') printf 'ssh-keygen -A\\n' >> "$FAKE_ROOT/actions"; touch "$FAKE_ROOT/host-key" ;;
            '-lf /etc/ssh/ssh_host_ed25519_key.pub')
                test -f "$FAKE_ROOT/host-key" && printf '256 SHA256:fakefingerprint remote (ED25519)\\n' ;;
            *) exit 2 ;;
        esac ;;
    ifconfig) test "$*" = -a && printf '  inet 127.0.0.1 netmask x\\n  inet 192.0.2.10 netmask x\\n' ;;
    base64) test "$*" = -D && "$FAKE_BASE64" "$FAKE_DECODE" ;;
    *) exit 2 ;;
esac
"""


class Mac:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "Users/legion"
        self.keys = self.home / ".ssh/authorized_keys"
        self.receipt = root / "workers/legion"
        self.actions = root / "actions"
        self.home.parent.mkdir(parents=True)
        commands = root / "bin"
        commands.mkdir()
        fake = commands / "fake"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)
        for tool in (
            "uname",
            "id",
            "dscl",
            "dsimport",
            "uuidgen",
            "createhomedir",
            "sudo",
            "stat",
            "xcode-select",
            "xcrun",
            "systemsetup",
            "dseditgroup",
            "sysadminctl",
            "ps",
            "ssh-keygen",
            "ifconfig",
            "base64",
            "mkdir",
            "mktemp",
        ):
            (commands / tool).symlink_to(fake.name)
        for tool in ("sh", "awk", "cat", "chmod", "grep", "mv", "od", "rm", "tail", "touch", "tr"):
            installed = shutil.which(tool)
            assert installed, tool
            (commands / tool).symlink_to(installed)

    def run(self, *options: str, answers: str = "", **settings: str) -> subprocess.CompletedProcess[str]:
        source = (REPO / "remote.sh").read_text(encoding="utf-8")
        source = source.replace("mac_home_base=/Users", f"mac_home_base='{self.home.parent}'")
        source = source.replace("mac_receipts=/var/db/legion-workers", f"mac_receipts='{self.receipt.parent}'")
        return run_remote(
            self.root,
            source,
            *options,
            answers=answers,
            FAKE_UUID=WORKER_UUID,
            FAKE_BASE64=shutil.which("base64") or "",
            FAKE_DECODE="-D" if sys.platform == "darwin" else "-d",
            FAKE_MKDIR=shutil.which("mkdir") or "",
            FAKE_MKTEMP=shutil.which("mktemp") or "",
            **settings,
        )


@pytest.fixture
def mac(fence: Fence) -> Mac:
    return Mac(fence.home / "remote-macos")


@pytest.mark.parametrize("restricted", [True, False])
def test_install_and_repeat(mac: Mac, restricted: bool) -> None:
    if restricted:
        (mac.root / "allowlist").touch()
    result = mac.run(answers=f"1\n\n{KEY}\ny\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("[y/N]") == 1
    assert "192.0.2.10" in result.stdout
    assert "127.0.0.1" not in result.stdout
    assert "SHA256:fakefingerprint remote (ED25519)" in result.stdout
    assert "    User legion" in result.stdout
    assert result.stdout.splitlines()[-1] == "REMOTE setup complete."
    assert mac.keys.read_text(encoding="utf-8") == f"{KEY}\n"
    assert (mac.root / "key-modes").read_text(encoding="utf-8").splitlines() == ["mkdir 0077", "mktemp 0077"]
    assert mac.receipt.read_text(encoding="utf-8").strip() == WORKER_UUID
    expected = ["systemsetup on", "dsimport", "createhomedir"]
    if restricted:
        expected.append("grant ssh")
    assert mac.actions.read_text(encoding="utf-8").splitlines() == [*expected, "ssh-keygen -A"]
    assert (mac.root / "allowlist").exists() == restricted

    repeat = mac.run("--install", "--user", "legion", answers=f"{KEY}\n")
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert "skip: authorized_keys (already done)" in repeat.stdout
    assert "skip: Remote Login (already done)" in repeat.stdout
    assert mac.keys.read_text(encoding="utf-8") == f"{KEY}\n"
    assert mac.actions.read_text(encoding="utf-8").splitlines() == [*expected, "ssh-keygen -A"]

    mac.keys.write_text("# Keep this line", encoding="utf-8")
    updated = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert updated.returncode == 0, updated.stdout + updated.stderr
    assert updated.stdout.count("[y/N]") == 1
    assert mac.keys.read_text(encoding="utf-8") == f"# Keep this line\n{KEY}\n"


def test_declined_plan_changes_nothing(mac: Mac) -> None:
    (mac.root / "allowlist").touch()
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\nn\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Create the local user legion" in result.stdout
    assert "Turn on Remote Login" in result.stdout
    assert "Add legion to the existing Remote Login list" in result.stdout
    assert result.stdout.splitlines()[-1] == "REMOTE setup cancelled."
    assert not mac.actions.exists()
    assert not mac.home.exists()
    assert not mac.receipt.exists()


@pytest.mark.parametrize("action", ["--install", "--uninstall"])
def test_refuses_foreign_user_even_with_a_stale_receipt(mac: Mac, action: str) -> None:
    mac.receipt.parent.mkdir(mode=0o700)
    mac.receipt.write_text(f"{WORKER_UUID}\n", encoding="utf-8")
    mac.home.mkdir()
    (mac.root / "user").write_text("12345678-1234-1234-1234-000000000000\n", encoding="utf-8")
    result = mac.run(action, "--user", "legion")
    assert result.returncode != 0
    assert "was not created by this setup" in result.stderr
    assert mac.home.exists()
    assert not mac.actions.exists()


@pytest.mark.parametrize(
    ("settings", "message", "actions"),
    [
        ({"FAKE_NO_GIT": "1"}, "xcode-select --install", []),
        ({"FAKE_PRIVACY": "1"}, "System Settings", ["systemsetup on"]),
    ],
)
def test_reports_system_setup_steps(mac: Mac, settings: dict[str, str], message: str, actions: list[str]) -> None:
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", **settings)
    assert result.returncode != 0
    assert message in result.stderr
    assert "raw privacy error" not in result.stderr
    assert (mac.actions.read_text(encoding="utf-8").splitlines() if mac.actions.exists() else []) == actions
    assert not mac.home.exists()
    assert not mac.receipt.exists()


def test_uninstall_removes_only_the_worker(mac: Mac) -> None:
    (mac.root / "allowlist").touch()
    install = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert install.returncode == 0, install.stdout + install.stderr
    mac.actions.unlink()
    busy = mac.run("--uninstall", "--user", "legion", FAKE_BUSY="1")
    assert busy.returncode != 0
    assert "stop its sessions" in busy.stderr
    declined = mac.run("--uninstall", "--user", "legion", answers="n\n")
    assert declined.returncode == 0, declined.stdout + declined.stderr
    assert declined.stdout.splitlines()[-1] == "REMOTE uninstall cancelled."
    assert not mac.actions.exists()
    removed = mac.run("--uninstall", "--user", "legion", answers="y\n")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert removed.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert mac.actions.read_text(encoding="utf-8").splitlines() == ["revoke ssh", "sysadminctl -deleteUser legion"]
    assert not mac.home.exists()
    assert not mac.receipt.exists()
    assert (mac.root / "allowlist").exists()
    assert (mac.root / "ssh-on").exists()

    repeat = mac.run("--uninstall", "--user", "legion")
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert "skip: local user and home for legion (already done)" in repeat.stdout
