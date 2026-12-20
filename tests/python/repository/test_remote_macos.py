import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, Fence
from remote_shell_harness import (
    KEY,
    KEY_WITH_COMMENT,
    SH,
    run_remote,
)

pytestmark = [pytest.mark.integration, pytest.mark.skipif(SH is None or sys.platform == "win32", reason="requires a POSIX terminal")]

WORKER_UUID = "12345678-1234-1234-1234-123456789ABC"
ADMIN_UUID = "ABCDEFAB-CDEF-ABCD-EFAB-CDEF00000050"
FAKE = """#!/bin/sh
case ${0##*/} in
    uname) test "$*" = -s && printf 'Darwin\\n' ;;
    awk)
        # Reject multiline -v values as older macOS awk does.
        assignment=no
        for arg do
            if [ "$assignment" = yes ]; then
                case "$arg" in *'
'*) exit 2 ;; esac
            fi
            assignment=no
            if [ "$arg" = -v ]; then assignment=yes; fi
        done
        exec "$FAKE_AWK" "$@" ;;
    id)
        case "$*" in
            -u) if [ "${FAKE_WORKER:-0}" = 1 ]; then printf '502\\n'; else printf '0\\n'; fi ;;
            '-u legion') test -f "$FAKE_ROOT/uid" && test -f "$FAKE_ROOT/user" && printf '502\\n' ;;
            '-Gn legion') printf '%s\\n' "${FAKE_GROUPS:-staff}" ;;
            *) exit 2 ;;
        esac ;;
    dscl)
        case "$*" in
            '. -list /Users UniqueID')
                printf 'root 0\\nadmin 501\\n'
                if [ -f "$FAKE_ROOT/uid" ] && [ -f "$FAKE_ROOT/user" ]; then printf 'legion 502\\n'; fi ;;
            '. -list /Users GeneratedUID')
                printf 'another-user 12345678-1234-1234-1234-000000000002\\nold-user 12345678-1234-1234-1234-000000000001\\n' ;;
            '. -list /Groups')
                printf 'admin\\n'
                if [ -f "$FAKE_ROOT/allowlist" ]; then printf 'com.apple.access_ssh\\n'; fi ;;
            '. -read /Groups/admin') printf 'GroupMembership: root admin %s\\n' "${FAKE_ADMIN_MEMBER:-}" ;;
            '. -read /Users/legion RecordName')
                test -f "$FAKE_ROOT/user" && printf 'RecordName: legion\\n' ;;
            '. -read /Users/legion GeneratedUID')
                test -s "$FAKE_ROOT/user" && printf 'GeneratedUID: %s\\n' "$(cat "$FAKE_ROOT/user")" ;;
            '. -read /Users/legion NFSHomeDirectory UserShell')
                test -f "$FAKE_ROOT/shell" &&
                    printf 'NFSHomeDirectory: %s/Users/legion\\nUserShell: %s\\n' "$FAKE_ROOT" "$(cat "$FAKE_ROOT/shell")" ;;
            '. -read /Users/legion')
                test -f "$FAKE_ROOT/password" || exit 2
                printf 'Password: %s\\n' "${FAKE_PASSWORD:-$(cat "$FAKE_ROOT/password")}"
                if [ "${FAKE_AUTHORITY:-0}" = 1 ]; then printf 'AuthenticationAuthority: ;ShadowHash;\\n'; fi ;;
            '. -create /Users/legion UserShell /usr/bin/false')
                test "${FAKE_FAIL_DISABLED_SHELL:-0}" = 0 || exit 2
                if [ ! -e "$FAKE_ROOT/user" ]; then
                    printf '12345678-1234-1234-1234-000000000000\\n' > "$FAKE_ROOT/user"
                fi
                printf '/usr/bin/false\\n' > "$FAKE_ROOT/shell" ;;
            '. -create /Users/legion GeneratedUID '*)
                test "$5" = "$(cat "$FAKE_ROOT/workers/legion")" || exit 2
                printf 'create user\\n' >> "$FAKE_ROOT/actions"
                printf '%s\\n' "$5" > "$FAKE_ROOT/user" ;;
            '. -create /Users/legion Password *')
                printf '%s\\n' "$5" > "$FAKE_ROOT/password" ;;
            '. -create /Users/legion RealName Legion worker'|'. -create /Users/legion PrimaryGroupID 20') ;;
            '. -create /Users/legion UniqueID 502') touch "$FAKE_ROOT/uid" ;;
            ". -create /Users/legion NFSHomeDirectory $FAKE_ROOT/Users/legion") ;;
            '. -create /Users/legion IsHidden 1') touch "$FAKE_ROOT/hidden" ;;
            '. -create /Users/legion UserShell /bin/zsh')
                test "${FAKE_FAIL_LOGIN_SHELL:-0}" = 0 || exit 2
                printf '/bin/zsh\\n' > "$FAKE_ROOT/shell" ;;
            '. -delete /Users/legion')
                test -f "$FAKE_ROOT/user" && test ! -e "$FAKE_ROOT/uid" || exit 2
                rm -f "$FAKE_ROOT/user" "$FAKE_ROOT/password" "$FAKE_ROOT/shell" ;;
            '. -read /Groups/com.apple.access_ssh')
                cat "$FAKE_ROOT/allowlist" || exit 2
                printf 'GroupMembership:'
                if [ -f "$FAKE_ROOT/old-member" ]; then printf ' old-user'; fi
                if [ -f "$FAKE_ROOT/member" ]; then printf ' legion'; fi
                printf '\\n' ;;
            *) exit 2 ;;
        esac ;;
    uuidgen) printf '%s\\n' "$FAKE_UUID" ;;
    createhomedir)
        test "$*" = '-c -u legion' && test -f "$FAKE_ROOT/user" || exit 2
        printf 'createhomedir\\n' >> "$FAKE_ROOT/actions"
        mkdir "$FAKE_ROOT/Users/legion" ;;
    sudo)
        if [ "$*" = 'dscl . -delete /Users/legion' ]; then exec "$@"; fi
        if [ "$*" = 'launchctl bootout user/502' ]; then exec "$@"; fi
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
            '%u') test "$FAKE_WORKER" = 1 && printf '%s\\n' "${FAKE_HOME_OWNER:-502}" ;;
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
                if [ "${FAKE_BAD_STATUS:-0}" = 1 ]; then printf 'raw privacy error\\n'; exit 0; fi
                if [ -f "$FAKE_ROOT/ssh-on" ]; then printf 'Remote Login: On\\n'; else printf 'Remote Login: Off\\n'; fi ;;
            '-setremotelogin on')
                test -f "$FAKE_ROOT/allowlist" && test -f "$FAKE_ROOT/member" || exit 2
                printf 'systemsetup on\\n' >> "$FAKE_ROOT/actions"
                # systemsetup may print a privacy denial even when its exit status is zero.
                if [ -n "${FAKE_PRIVACY:-}" ]; then
                    printf 'raw privacy error\\n' >&2
                    exit "$FAKE_PRIVACY"
                fi
                touch "$FAKE_ROOT/ssh-on" ;;
            *) exit 2 ;;
        esac ;;
    dseditgroup)
        case "$*" in
            '-o create -n /Local/Default -r Remote Login com.apple.access_ssh')
                test ! -e "$FAKE_ROOT/allowlist" || exit 2
                printf 'create list\\n' >> "$FAKE_ROOT/actions"; touch "$FAKE_ROOT/allowlist" ;;
            '-o checkmember -n /Local/Default -m legion com.apple.access_ssh')
                if [ -f "$FAKE_ROOT/member" ]; then printf 'yes legion is a member\\n'; else printf 'no legion is NOT a member\\n'; fi ;;
            '-o edit -n /Local/Default -a legion -t user com.apple.access_ssh')
                test -f "$FAKE_ROOT/allowlist" || exit 2
                printf 'grant ssh\\n' >> "$FAKE_ROOT/actions"; touch "$FAKE_ROOT/member" ;;
            '-o edit -n /Local/Default -d legion -t user com.apple.access_ssh')
                printf 'revoke ssh\\n' >> "$FAKE_ROOT/actions"; rm "$FAKE_ROOT/member" ;;
            *) exit 2 ;;
        esac ;;
    sysadminctl)
        test "$*" = '-deleteUser legion' || exit 2
        printf 'sysadminctl -deleteUser legion\\n' >> "$FAKE_ROOT/actions"
        rm "$FAKE_ROOT/user"
        if [ "${FAKE_KEEP_HOME:-0}" = 0 ]; then rm -rf "$FAKE_ROOT/Users/legion"; fi ;;
    ps)
        printf 'UID RUID STAT\\n'
        if [ -f "$FAKE_ROOT/busy" ]; then printf '502 0 S\\n'; fi ;;
    launchctl)
        test "$*" = 'bootout user/502' && rm "$FAKE_ROOT/busy" ;;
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
        self.allowlist = root / "allowlist"
        self.home.parent.mkdir(parents=True)
        self.allowlist.write_text(f"NestedGroups: {ADMIN_UUID}\n", encoding="utf-8")
        commands = root / "bin"
        commands.mkdir()
        fake = commands / "fake"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)
        for tool in (
            "uname",
            "awk",
            "id",
            "dscl",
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
            "launchctl",
            "ssh-keygen",
            "ifconfig",
            "base64",
            "mkdir",
            "mktemp",
        ):
            (commands / tool).symlink_to(fake.name)
        for tool in ("sh", "cat", "chmod", "grep", "mv", "od", "rm", "touch", "tr"):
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
            FAKE_AWK=shutil.which("awk") or "",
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
@pytest.mark.parametrize("ssh_on", [True, False])
def test_install_and_repeat(mac: Mac, restricted: bool, ssh_on: bool) -> None:
    if restricted:
        (mac.root / "old-member").touch()
    else:
        mac.allowlist.unlink()
    if ssh_on:
        (mac.root / "ssh-on").touch()
    result = mac.run(answers=f"1\n\n{KEY}\ny\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[:6] == [
        "1. Set up this computer as a Legion worker",
        "2. Remove the worker user",
        "Choose 1 or 2.",
        "Setup creates a separate user on this computer.",
        "Legion signs in as that user to work away from your own files.",
        "Worker user name (press Enter for legion)",
    ]
    assert result.stdout.count("[y/N]") == 1
    assert "Paste one HOST public key line" in result.stdout
    assert "192.0.2.10" in result.stdout
    assert "127.0.0.1" not in result.stdout
    assert "SHA256:fakefingerprint remote (ED25519)" in result.stdout
    assert "    User legion" in result.stdout
    assert "with claude, codex or copilot in place of <tool>" in result.stdout
    assert result.stdout.splitlines()[-1] == "REMOTE setup complete."
    assert mac.keys.read_text(encoding="utf-8") == f"{KEY}\n"
    assert (mac.root / "key-modes").read_text(encoding="utf-8").splitlines() == ["mkdir 0077", "mktemp 0077"]
    assert mac.receipt.read_text(encoding="utf-8").strip() == WORKER_UUID
    assert (mac.root / "hidden").exists()
    expected = ["create user", "createhomedir"]
    if not ssh_on and not restricted:
        assert "Turn on Remote Login for legion only." in result.stdout
        expected.append("create list")
    if restricted or not ssh_on:
        expected.append("grant ssh")
    if not ssh_on:
        if restricted:
            assert "Turn on Remote Login for legion, this Mac's administrators, old-user." in result.stdout
        expected.append("systemsetup on")
    else:
        assert "Turn on Remote Login" not in result.stdout
    assert mac.actions.read_text(encoding="utf-8").splitlines() == [*expected, "ssh-keygen -A"]
    assert mac.allowlist.exists() == (restricted or not ssh_on)
    if restricted:
        assert mac.allowlist.read_text(encoding="utf-8") == f"NestedGroups: {ADMIN_UUID}\n"
    assert (mac.root / "old-member").exists() == restricted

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


def test_install_with_key_option(mac: Mac) -> None:
    result = mac.run("--install", "--user", "legion", "--key", KEY_WITH_COMMENT, answers="y\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Paste one HOST public key line" not in result.stdout
    assert "Apply this setup on REMOTE? [y/N]" in result.stdout
    assert "192.0.2.10" in result.stdout
    assert "Return to legion remote setup on HOST and enter one of the addresses shown above." in result.stdout
    assert "Host build-box" not in result.stdout
    assert mac.keys.read_bytes() == f"{KEY_WITH_COMMENT}\n".encode()
    assert not (mac.root / "pwned").exists()


@pytest.mark.parametrize(("key", "via_option"), [("ssh-ed25519 !!!", False), ("ssh-ed25519 !!!", True), (f"command=whoami {KEY}", True), (f" {KEY}\r", True)])
def test_install_refuses_bad_key(mac: Mac, key: str, via_option: bool) -> None:
    options = ("--key", key) if via_option else ()
    result = mac.run("--install", "--user", "legion", *options, answers="" if via_option else f"{key}\n")
    assert result.returncode != 0
    assert result.stderr.strip() == "REMOTE setup failed. Use one public key line starting with ssh-ed25519 or ssh-rsa."
    assert ("Paste one HOST public key line" in result.stdout) is not via_option
    assert not mac.actions.exists()
    assert not mac.home.exists()


@pytest.mark.parametrize(
    ("access_list", "planned_access"),
    [
        (f"NestedGroups: {ADMIN_UUID}\n", "legion, this Mac's administrators"),
        (
            f"NestedGroups: {ADMIN_UUID} {WORKER_UUID}\n",
            "legion, this Mac's administrators, other groups on the Remote Login list",
        ),
        ("GroupMembers: 12345678-1234-1234-1234-000000000001\n", "legion, old-user"),
        (
            (f"GroupMembership: LEGION old-user\nGroupMembers: 12345678-1234-1234-1234-000000000001 12345678-1234-1234-1234-000000000002\nNestedGroups: {ADMIN_UUID} {WORKER_UUID}\n"),
            "legion, old-user, another-user, this Mac's administrators, other groups on the Remote Login list",
        ),
        ("", "legion only"),
    ],
)
def test_declined_plan_changes_nothing(mac: Mac, access_list: str, planned_access: str) -> None:
    mac.allowlist.write_text(access_list, encoding="utf-8")
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\nn\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Create the local user legion" in result.stdout
    assert f"Turn on Remote Login for {planned_access}." in result.stdout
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
    assert "dscl . -delete" not in result.stderr
    assert mac.home.exists()
    assert not mac.actions.exists()


@pytest.mark.parametrize(
    ("settings", "message"),
    [({"FAKE_NO_GIT": "1"}, "xcode-select --install"), ({"FAKE_BAD_STATUS": "1"}, "Check Remote Login in System Settings > General > Sharing")],
)
def test_reports_system_setup_steps(mac: Mac, settings: dict[str, str], message: str) -> None:
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", **settings)
    assert result.returncode != 0
    assert message in result.stderr
    assert "raw privacy error" not in result.stderr
    assert not mac.actions.exists()
    assert not mac.home.exists()
    assert not mac.receipt.exists()


@pytest.mark.parametrize("privacy_status", ["0", "1"])
def test_retries_after_enabling_remote_login_in_system_settings(mac: Mac, privacy_status: str) -> None:
    failed = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", FAKE_PRIVACY=privacy_status)
    assert failed.returncode != 0
    assert failed.stderr == "REMOTE setup failed. Turn on Remote Login in System Settings > General > Sharing > Remote Login, then run setup again.\n"
    assert mac.allowlist.read_text(encoding="utf-8") == f"NestedGroups: {ADMIN_UUID}\n"
    assert (mac.root / "member").exists()
    assert not (mac.root / "ssh-on").exists()
    before = mac.actions.read_text(encoding="utf-8")
    (mac.root / "ssh-on").touch()
    repeat = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", FAKE_PRIVACY=privacy_status)
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert mac.actions.read_text(encoding="utf-8") == before + "ssh-keygen -A\n"


@pytest.mark.parametrize(
    ("action", "next_step", "settings", "reason"),
    [
        ("--install", "setup", {"FAKE_AUTHORITY": "1"}, "has an authentication authority"),
        ("--uninstall", "uninstall", {"FAKE_PASSWORD": "changed"}, "does not have an unusable password"),
        ("--install", "setup", {"FAKE_FAIL_DISABLED_SHELL": "1"}, "Could not finish creating the worker record"),
    ],
)
def test_recovers_incomplete_worker(mac: Mac, action: str, next_step: str, settings: dict[str, str], reason: str) -> None:
    delete = "sudo dscl . -delete /Users/legion"
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", **settings)
    assert result.returncode != 0
    assert reason in result.stderr
    assert f"Run {delete} on REMOTE, then run setup again for legion." in result.stderr
    if "FAKE_FAIL_DISABLED_SHELL" not in settings:
        assert (mac.root / "shell").read_text(encoding="utf-8").strip() == "/usr/bin/false"
    assert mac.actions.read_text(encoding="utf-8") == "create user\n"
    assert not mac.keys.exists()

    repeat = mac.run(action, "--user", "legion")
    assert repeat.returncode != 0
    assert "worker record for legion is incomplete" in repeat.stderr
    assert f"Run {delete} on REMOTE, then run {next_step} again for legion." in repeat.stderr
    assert mac.actions.read_text(encoding="utf-8") == "create user\n"
    assert (mac.root / "user").read_text(encoding="utf-8").strip() == WORKER_UUID

    cleared = run_remote(mac.root, f"{delete}\n", answers="")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert mac.receipt.exists()
    finished = mac.run(action, "--user", "legion", answers=f"{KEY}\ny\n" if action == "--install" else "")
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert finished.stdout.splitlines()[-1] == f"REMOTE {next_step} complete."
    if action == "--install":
        assert mac.keys.is_file()
        assert (mac.root / "user").read_text(encoding="utf-8").strip() == WORKER_UUID
    else:
        assert not mac.receipt.exists()


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"FAKE_AUTHORITY": "1"}, "has an authentication authority"),
        ({"FAKE_PASSWORD": "changed"}, "does not have an unusable password"),
        ({"FAKE_FAIL_LOGIN_SHELL": "1"}, "login shell"),
    ],
)
def test_recovers_complete_worker(mac: Mac, settings: dict[str, str], reason: str) -> None:
    create_settings = settings if "FAKE_FAIL_LOGIN_SHELL" in settings else {}
    created = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", **create_settings)
    assert created.returncode == (1 if create_settings else 0), created.stdout + created.stderr
    recovery = "Run uninstall for legion, then run setup again."
    if create_settings:
        assert recovery in created.stderr

    repeat = mac.run("--install", "--user", "legion", answers=f"{KEY}\n", **settings)
    assert repeat.returncode != 0
    assert reason in repeat.stderr
    assert recovery in repeat.stderr
    assert "dscl . -delete" not in repeat.stderr

    removed = mac.run("--uninstall", "--user", "legion", answers="y\n")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert removed.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert not mac.receipt.exists()
    finished = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert finished.stdout.splitlines()[-1] == "REMOTE setup complete."


def test_reuses_identity_from_interrupted_install(mac: Mac) -> None:
    interrupted_uuid = "12345678-1234-1234-1234-000000000000"
    mac.receipt.parent.mkdir(mode=0o700)
    mac.receipt.write_text(f"{interrupted_uuid}\n", encoding="utf-8")
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (mac.root / "user").read_text(encoding="utf-8").strip() == interrupted_uuid
    assert mac.receipt.read_text(encoding="utf-8").strip() == interrupted_uuid


def test_refuses_worker_name_already_listed_as_admin(mac: Mac) -> None:
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", FAKE_ADMIN_MEMBER="legion")
    assert result.returncode != 0
    assert "legion is listed in admin" in result.stderr
    assert not mac.actions.exists()


def test_refuses_effective_admin_membership_before_enabling_login_shell(mac: Mac) -> None:
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", FAKE_GROUPS="staff admin")
    assert result.returncode != 0
    assert "has administrator privileges" in result.stderr
    assert (mac.root / "shell").read_text(encoding="utf-8").strip() == "/usr/bin/false"
    assert not mac.keys.exists()
    assert not (mac.root / "member").exists()


def test_keeps_worker_side_error(mac: Mac) -> None:
    result = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n", FAKE_HOME_OWNER="501")
    assert result.returncode != 0
    assert "Have the REMOTE administrator set the owner of" in result.stderr
    assert not mac.keys.exists()
    assert not (mac.root / "ssh-on").exists()


def test_uninstall_removes_only_the_worker(mac: Mac) -> None:
    install = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert install.returncode == 0, install.stdout + install.stderr
    mac.actions.unlink()
    (mac.root / "busy").touch()
    busy = mac.run("--uninstall", "--user", "legion")
    assert busy.returncode != 0
    assert busy.stderr.startswith("REMOTE uninstall failed.")
    assert "sudo launchctl bootout user/502" in busy.stderr
    bootout = run_remote(mac.root, "sudo launchctl bootout user/502\n", answers="")
    assert bootout.returncode == 0, bootout.stdout + bootout.stderr
    declined = mac.run("--uninstall", "--user", "legion", answers="n\n")
    assert declined.returncode == 0, declined.stdout + declined.stderr
    assert declined.stdout.splitlines()[-1] == "REMOTE uninstall cancelled."
    assert not mac.actions.exists()
    removed = mac.run("--uninstall", "--user", "legion", answers="y\n")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert removed.stdout.index("macOS may ask to let Terminal administer the computer") < removed.stdout.index("Removing the local user")
    assert removed.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert mac.actions.read_text(encoding="utf-8").splitlines() == ["revoke ssh", "sysadminctl -deleteUser legion"]
    assert not mac.home.exists()
    assert not mac.receipt.exists()
    assert mac.allowlist.read_text(encoding="utf-8") == f"NestedGroups: {ADMIN_UUID}\n"
    assert (mac.root / "ssh-on").exists()

    repeat = mac.run("--uninstall", "--user", "legion")
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert "skip: local user and home for legion (already done)" in repeat.stdout


def test_resumes_uninstall_after_partial_home_removal(mac: Mac) -> None:
    installed = mac.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    failed = mac.run("--uninstall", "--user", "legion", answers="y\n", FAKE_KEEP_HOME="1")
    assert failed.returncode != 0
    assert mac.receipt.exists()
    assert not (mac.root / "user").exists()

    repeat = mac.run("--uninstall", "--user", "legion")
    assert repeat.returncode != 0
    assert "remove the remaining home" in repeat.stderr
    assert "run uninstall again" in repeat.stderr
    assert "Full Disk Access" in repeat.stderr
    assert mac.home.exists()
    assert mac.receipt.exists()

    mac.home.rename(mac.home.with_name("leftover-home"))
    finished = mac.run("--uninstall", "--user", "legion")
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert finished.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert not mac.receipt.exists()
