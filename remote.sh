#!/bin/sh
# The REMOTE administrator runs this on Linux or macOS.
export LC_ALL=C
worker_mark='Legion worker'
# An unusable password hash that also permits public-key login without PAM.
locked_password='*locked*'
host_key=/etc/ssh/ssh_host_ed25519_key.pub

say() { printf '%s\n' "$*"; }
skip() { say "skip: $* (already done)"; }
fail() { say "REMOTE $action_label failed. $*" >&2; exit 1; }
cancel() { say "REMOTE $action_label cancelled."; exit 0; }
have() { command -v "$1" >/dev/null 2>&1; }

ask() {
    say "$1"
    IFS= read -r answer <&3 || fail "Run $action_label again from an interactive terminal and answer its prompts."
}

confirm() {
    ask "$1 [y/N]"
    case $answer in [yY]|[yY][eE][sS]) ;; *) cancel ;; esac
}

lookup_worker() {
    have getent || fail 'Install getent using your distribution, then run setup again.'
    account=$(getent passwd "$name") || {
        [ "$?" -eq 2 ] || fail 'Check the REMOTE user database, then run setup again.'
        return
    }
    IFS=: read -r login _ worker_uid worker_gid comment worker_home login_shell <<EOF
$account
EOF
    [ "$login" = "$name" ] && [ "$worker_uid" -gt 0 ] || fail 'Choose a standard local worker user.'
    [ "$comment" = "$worker_mark" ] || fail "The user $name lacks the Legion worker comment. Choose a different user name for setup or use the name of an existing Legion worker."
    groups=$(id -Gn "$name") || fail "Check the group memberships for $name."
    case $worker_home in
        /|*/|*//*|*/../*|*/..|*/./*|*/.) fail "Set a dedicated home directory for $name, then run setup again." ;;
        /*) ;;
        *) fail "Set an absolute home directory for $name, then run setup again." ;;
    esac
}

check_admin_groups() {
    for group in sudo wheel admin; do
        case " $groups " in *" $group "*) fail "The user $name belongs to $group. Choose a standard Legion worker user." ;; esac
        # A group can already list a name before the corresponding login exists.
        group_entry=$(getent group "$group") || {
            [ "$?" -eq 2 ] || fail 'Check the REMOTE group database, then run setup again.'
            continue
        }
        group_id=${group_entry%:*}
        if [ "${group_id##*:}" = "$worker_gid" ]; then
            fail "The user $name belongs to $group. Choose a standard Legion worker user."
        fi
        case ",${group_entry##*:}," in *",$name,"*) fail "The user $name belongs to $group. Choose a standard Legion worker user." ;; esac
    done
}

read_public_key() {
    if [ "${public_key+x}" ]; then
        answer=$public_key
    else
        say 'HOST is the computer that will connect to this worker.'
        say 'No SSH key on HOST yet? Run ssh-keygen -t ed25519 there first.'
        say 'On HOST, copy the public key using the command for your system.'
        say '  Windows (PowerShell)  Get-Content $HOME\.ssh\id_ed25519.pub | Set-Clipboard'
        say '  macOS                 pbcopy < ~/.ssh/id_ed25519.pub'
        say '  Linux                 cat ~/.ssh/id_ed25519.pub'
        say 'If the prompt is still waiting after you paste, press Enter.'
        ask 'Paste one HOST public key line'
    fi
    bad_key='Use one public key line starting with ssh-ed25519 or ssh-rsa.'
    case $answer in *"$(printf '\r')"*|*'
'*) fail "$bad_key" ;; esac
    IFS=' 	' read -r key_type key_blob key_comment <<EOF
$answer
EOF
    case $key_type in
        ssh-ed25519) type_length='\013' ;;
        ssh-rsa) type_length='\007' ;;
        *) fail "$bad_key" ;;
    esac
    [ "$((${#key_blob} % 4))" -eq 0 ] && printf '%s\n' "$key_blob" | grep -Eq '^[A-Za-z0-9+/]+={0,2}$' || fail "$bad_key"
    # An OpenSSH key starts with the length and name of its type, followed by key data.
    header=$(printf '\000\000\000%b%s' "$type_length" "$key_type" | od -An -tx1 | tr -d ' \n')
    decoded=$(printf '%s' "$key_blob" | base64 "$base64_decode" 2>/dev/null | od -An -v -tx1 | tr -d ' \n')
    case $decoded in "$header"*) ;; *) fail "$bad_key" ;; esac
    [ "${#decoded}" -gt "$((2 * (8 + ${#key_type})))" ] || fail "$bad_key"
    key="$key_type $key_blob${key_comment:+ $key_comment}"
}

manage_authorized_keys() {
    # The worker owns these paths. Do the file work with the worker's rights.
    key_action=$1
    if [ "$remote_system" = Darwin ]; then
        set -- sudo -H -u "$name" -- /bin/sh -c
    else
        set -- su -s /bin/sh -c
    fi
    key_commands='
        home=$1
        action=$2
        type=$3
        blob=$4
        key=$5
        system=$6
        ssh=$home/.ssh
        keys=$ssh/authorized_keys
        uid=$(id -u) || exit 1
        if [ "$system" = Darwin ]; then
            file_stat() { stat -f "$2" "$3"; }
        else
            file_stat() { stat -c "$1" "$3"; }
        fi
        for path in "$home" "$ssh" "$keys"; do
            if [ -L "$path" ] || { [ -f "$path" ] && [ "$(file_stat %h %l "$path")" != 1 ]; }; then
                printf "Use an ordinary folder or file in place of the link at %s.\n" "$path" >&2
                exit 1
            fi
        done
        if [ ! -d "$home" ] || { [ -e "$ssh" ] && [ ! -d "$ssh" ]; } || { [ -e "$keys" ] && [ ! -f "$keys" ]; }; then
            printf "Use an ordinary worker home and .ssh directory with an authorized_keys file.\n" >&2
            exit 1
        fi
        for path in "$home" "$ssh" "$keys"; do
            if [ -e "$path" ] && [ "$(file_stat %u %u "$path")" != "$uid" ]; then
                printf "Have the REMOTE administrator set the owner of %s to the worker user.\n" "$path" >&2
                exit 1
            fi
        done
        key_present() {
            [ -f "$keys" ] && awk -v type="$type" -v blob="$blob" '\''
                /^[[:space:]]*#/ {next}
                # A key can have options ahead of its type. Keep its existing restrictions.
                {for (i=1; i<NF; i++) if ($i == type && $(i+1) == blob) found=1}
                END {exit !found}
            '\'' "$keys"
        }
        if [ "$action" = plan ]; then
            key_present && [ "$(file_stat %a %Lp "$ssh")" = 700 ] && [ "$(file_stat %a %Lp "$keys")" = 600 ] || exit 3
        fi
        [ "$action" = save ] || exit 0

        umask 077
        if [ ! -d "$ssh" ]; then mkdir "$ssh" || exit 1; fi
        permissions_changed=no
        if [ "$(file_stat %a %Lp "$ssh")" != 700 ]; then
            chmod 700 "$ssh" || exit 1
            permissions_changed=yes
        fi
        if [ -f "$keys" ] && [ "$(file_stat %a %Lp "$keys")" != 600 ]; then
            chmod 600 "$keys" || exit 1
            permissions_changed=yes
        fi

        if key_present; then
            printf "skip: authorized_keys (already done)\n"
        else
            printf "Saving the HOST public key in authorized_keys.\n"
            temporary=$(mktemp "$ssh/.authorized_keys.XXXXXX") || exit 1
            trap '\''rm -f "$temporary"'\'' EXIT
            # Preserve existing lines, including a last line without a newline.
            if [ -f "$keys" ]; then awk 1 "$keys" >"$temporary" || exit 1; fi
            printf "%s\n" "$key" >>"$temporary" && mv -f "$temporary" "$keys" || exit 1
            permissions_changed=yes
        fi
        if [ "$permissions_changed" = no ]; then printf "skip: authorized_keys permissions (already done)\n"; fi
    '
    if [ "$remote_system" = Linux ]; then
        "$@" "$key_commands" "$name" sh "$worker_home" "$key_action" "$key_type" "$key_blob" "$key" Linux 3<&- ||
            fail "Check the SSH files for $name, then run setup again."
    else
        "$@" "$key_commands" sh "$worker_home" "$key_action" "$key_type" "$key_blob" "$key" Darwin 3<&- || {
            [ "$key_action:$?" != plan:3 ] || return 3
            fail "Check the SSH files for $name. If macOS blocks terminal access, use System Settings > Privacy & Security > Full Disk Access, then run setup again."
        }
    fi
}

plan_packages() {
    packages=
    if have sshd; then skip 'OpenSSH Server'; else packages='openssh-server'; fi
    if have git; then skip Git; else packages="$packages git"; fi
    if have curl; then skip curl; else packages="$packages curl"; fi
    if have apk; then
        if ! have useradd || ! have userdel || ! have usermod; then packages="$packages shadow"; fi
        if [ ! -x /bin/bash ]; then packages="$packages bash"; fi
    elif ! have useradd || ! have userdel || ! have usermod || [ ! -x /bin/bash ]; then
        fail 'Install the system user management tools and /bin/bash, then run setup again.'
    fi
    package_manager=
    [ -n "$packages" ] || return 0
    for manager in apt-get apt dnf yum zypper apk; do
        if have "$manager"; then package_manager=$manager; break; fi
    done
    case $package_manager in
        apt-get|apt|dnf|yum) package_options='install -y' ;;
        zypper) package_options='--non-interactive install' ;;
        apk) package_options=add ;;
        *) fail "Install the missing packages ($packages) with your package manager, then run setup again." ;;
    esac
    say "  $package_manager $package_options ${packages# }"
    confirm 'Install the missing packages on REMOTE?'
}

plan_firewall() {
    allow_ufw=no
    allow_firewalld_runtime=no
    allow_firewalld_permanent=no
    if have ufw; then
        ufw_status=$(ufw status) || fail 'Check ufw on REMOTE, then run setup again.'
        if printf '%s\n' "$ufw_status" | grep -qx 'Status: active'; then
            if printf '%s\n' "$ufw_status" | grep -Eq '^(22(/tcp)?|OpenSSH)[[:blank:]]+ALLOW([[:blank:]]+IN)?[[:blank:]]+Anywhere[[:blank:]]*$'; then
                skip 'ufw SSH rule'
            else
                say '  ufw allow 22/tcp'
                confirm 'Allow inbound SSH through ufw on REMOTE?'
                allow_ufw=yes
            fi
        fi
    fi
    if have firewall-cmd && firewall-cmd --state >/dev/null 2>&1; then
        firewall_zone=$(firewall-cmd --get-default-zone) || fail 'Check firewalld on REMOTE, then run setup again.'
        if ! firewall-cmd --zone="$firewall_zone" --query-service=ssh >/dev/null; then
            allow_firewalld_runtime=yes
            say "  firewall-cmd --zone=$firewall_zone --add-service=ssh"
        fi
        if ! firewall-cmd --zone="$firewall_zone" --permanent --query-service=ssh >/dev/null; then
            allow_firewalld_permanent=yes
            say "  firewall-cmd --zone=$firewall_zone --permanent --add-service=ssh"
        fi
        if [ "$allow_firewalld_runtime:$allow_firewalld_permanent" = no:no ]; then
            skip 'firewalld SSH rule'
        else
            confirm "Allow inbound SSH in the firewalld zone $firewall_zone?"
        fi
    fi
}

enable_ssh() {
    if have systemctl && systemctl show --property=Version >/dev/null 2>&1; then
        unit=sshd.service
        if systemctl is-enabled --quiet ssh.socket || systemctl is-active --quiet ssh.socket; then
            unit=ssh.socket
        elif [ "$(systemctl show --property=LoadState ssh.service)" = LoadState=loaded ]; then
            unit=ssh.service
        fi
        if systemctl is-enabled --quiet "$unit"; then
            skip 'SSH service enabled'
        else
            say "Enabling $unit on REMOTE."
            systemctl enable "$unit" || fail "Check systemctl status $unit, then run setup again."
        fi
        if systemctl is-active --quiet "$unit"; then
            skip 'SSH service running'
        else
            say "Starting $unit on REMOTE."
            systemctl start "$unit" || fail "Check systemctl status $unit, then run setup again."
        fi
    elif have rc-service && have rc-update; then
        say 'On REMOTE, enable and start SSH with OpenRC.'
        say '  rc-update add sshd default'
        say '  rc-service sshd start'
    else
        # Debian and Ubuntu name the service ssh; other systems use sshd.
        if [ -e /etc/init.d/ssh ]; then service_name=ssh; else service_name=sshd; fi
        say 'On REMOTE, enable SSH at boot with your service manager and start it.'
        say "  service $service_name start"
    fi
}

show_host_steps() {
    say 'REMOTE IPv4 addresses'
    addresses=
    if [ "$remote_system" = Darwin ]; then
        addresses=$(ifconfig -a 2>/dev/null | awk '$1 == "inet" && $2 !~ /^127\./ {print "  " $2}')
    elif interfaces=$(ip -4 addr show scope global 2>/dev/null); then
        addresses=$(printf '%s\n' "$interfaces" | awk '$1 == "inet" {sub(/\/.*/, "", $2); print "  " $2}')
    elif interfaces=$(hostname -I 2>/dev/null); then
        addresses=$(printf '%s\n' "$interfaces" | awk '{for (i=1; i<=NF; i++) if ($i ~ /^[0-9.]+$/) print "  " $i}')
    fi
    say "${addresses:-  Connect REMOTE to a network to get an IPv4 address.}"
    if [ "$remote_system" = Linux ] && ! fingerprint=$(ssh-keygen -lf "$host_key" 2>/dev/null); then
        say 'Generating missing SSH host keys on REMOTE.'
        ssh-keygen -A || fail 'Check the OpenSSH host keys on REMOTE, then run setup again.'
        fingerprint=$(ssh-keygen -lf "$host_key") || fail 'Check the OpenSSH ed25519 host key on REMOTE, then run setup again.'
    fi
    say 'REMOTE SSH host key fingerprint'
    say "$fingerprint"
    if [ "${public_key+x}" ]; then
        say 'Return to legion remote setup on HOST and enter one of the addresses shown above.'
    else
        say 'On HOST, put this in ~/.ssh/config. Use an IPv4 address shown above.'
        say 'Host build-box'
        say '    HostName <address>'
        say "    User $name"
        say '    IdentityFile ~/.ssh/id_ed25519'
        say 'Set IdentityFile to the matching private key on HOST if you used a different key.'
        say 'On HOST, connect and compare the fingerprint above before accepting it.'
        say '  ssh build-box'
        say 'After SSH works without a password prompt, run this on HOST with claude, codex or copilot in place of <tool>.'
        say '  legion account add <tool> --remote build-box'
    fi
    say 'Keep REMOTE awake while it is plugged in so HOST can reach it.'
}

install_worker() {
    read_public_key
    if [ -n "$account" ]; then
        [ "$login_shell" = /bin/bash ] || fail "Set the login shell for $name to /bin/bash, then run setup again."
        manage_authorized_keys check
        password_status=$(passwd -S "$name") || fail "Check the password status for $name, then run setup again."
        IFS=' ' read -r login password_status details <<EOF
$password_status
EOF
    else
        home_base=/home
        if have useradd; then
            defaults=$(useradd -D) || fail 'Check the useradd defaults, then run setup again.'
            home_base=$(printf '%s\n' "$defaults" | sed -n 's/^HOME=//p')
        fi
        case $home_base in /*) ;; *) fail 'Set an absolute home base in the useradd defaults, then run setup again.' ;; esac
        [ -d "$home_base" ] || fail "Create the home base directory $home_base, then run setup again."
        worker_home=${home_base%/}/$name
        if [ -e "$worker_home" ] || [ -L "$worker_home" ]; then
            fail "There is no worker account for $worker_home. Move the existing folder or choose a different user name."
        fi
    fi
    plan_packages
    plan_firewall

    if [ -n "$package_manager" ]; then
        say 'Installing the missing packages on REMOTE.'
        # The options and package names come only from the fixed lists above.
        "$package_manager" $package_options $packages || fail 'Check the package manager output, then run setup again.'
    fi
    if [ -n "$account" ]; then
        skip "local user $name"
        case $password_status in
            L|LK) skip 'worker password' ;;
            *)
                say "Locking the password for $name."
                usermod -p "$locked_password" "$name" || fail "Check the password settings for $name, then run setup again." ;;
        esac
    else
        say "Creating the local user $name."
        # Use a private primary group and override any default supplementary groups.
        useradd -m -U -G '' -d "$worker_home" -s /bin/bash -c "$worker_mark" -p "$locked_password" "$name" || fail 'Check the useradd output, then run setup again.'
    fi
    manage_authorized_keys save
    enable_ssh
    if [ "$allow_ufw" = yes ]; then
        say 'Allowing inbound SSH through ufw on REMOTE.'
        ufw allow 22/tcp || fail 'Check ufw on REMOTE, then run setup again.'
    fi
    if [ "$allow_firewalld_permanent:$allow_firewalld_runtime" != no:no ]; then
        say "Allowing inbound SSH in the firewalld zone $firewall_zone."
        if [ "$allow_firewalld_permanent" = yes ]; then
            firewall-cmd --zone="$firewall_zone" --permanent --add-service=ssh || fail 'Check firewalld on REMOTE, then run setup again.'
        fi
        if [ "$allow_firewalld_runtime" = yes ]; then
            firewall-cmd --zone="$firewall_zone" --add-service=ssh || fail 'Check firewalld on REMOTE, then run setup again.'
        fi
    fi
    show_host_steps
    say 'REMOTE setup complete.'
}

show_retire_steps() {
    say 'On HOST, settle the worker runs and remove each Legion account that uses this worker. Then forget the enrollment.'
    say '  legion account remove <id>'
    say '  legion remote remove <alias>'
}

uninstall_worker() {
    show_retire_steps
    if [ -n "$account" ]; then
        have userdel || fail 'Install the system user management tools, then run uninstall again.'
        [ ! -L "$worker_home" ] || fail "Use an ordinary folder in place of the link at $worker_home."
        # Wide headings keep BusyBox ps from truncating user names. Zombies (state Z) cannot be stopped, so they do not block.
        heading=________________________________
        processes=$(ps -e -o "user=$heading" -o "ruser=$heading" -o "stat=$heading") || fail "Check the running processes for $name, then run uninstall again."
        if printf '%s\n' "$processes" | awk -v name="$name" -v uid="$worker_uid" 'NR > 1 && $3 !~ /^Z/ && ($1 == name || $2 == name || $1 == uid || $2 == uid) {found=1} END {exit !found}'; then
            fail "Sign out $name and stop its sessions on REMOTE before running uninstall again."
        fi
        say "Uninstall will remove the local user $name and all its files in $worker_home."
        confirm 'Remove the worker user and its home?'
        say "Removing the local user $name and its home."
        userdel -r "$name" || fail 'Check the userdel output, then run uninstall again.'
    else
        skip "local user and home for $name"
    fi
    say 'OpenSSH Server and installed packages stay available on REMOTE.'
    say 'REMOTE uninstall complete.'
}

# macOS uses local Directory Services records and the system Remote Login service.
mac_home_base=/Users
mac_receipts=/var/db/legion-workers
mac_ssh_group=com.apple.access_ssh
mac_privacy='If macOS blocks terminal access, use System Settings > Privacy & Security > Full Disk Access, then try again.'

mac_incomplete_worker() {
    fail "$1 Run sudo dscl . -delete /Users/$name on REMOTE, then run $action_label again for $name."
}

mac_lookup_worker() {
    account=
    worker_home=$mac_home_base/$name
    mac_receipt=$mac_receipts/$name
    mac_uuid=
    if [ -e "$mac_receipts" ] || [ -L "$mac_receipts" ]; then
        [ -d "$mac_receipts" ] && [ ! -L "$mac_receipts" ] &&
            [ "$(stat -f '%u:%Lp' "$mac_receipts" 2>/dev/null)" = 0:700 ] ||
            fail "Use a root-owned folder with mode 700 at $mac_receipts."
        if [ -e "$mac_receipt" ] || [ -L "$mac_receipt" ]; then
            [ -f "$mac_receipt" ] && [ ! -L "$mac_receipt" ] ||
                fail "Check the setup record for $name in $mac_receipts."
            mac_uuid=$(cat "$mac_receipt" 2>/dev/null) || fail "Check the setup record for $name in $mac_receipts."
            printf '%s\n' "$mac_uuid" | grep -Eiq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' ||
                fail "Check the setup record for $name in $mac_receipts."
        fi
    fi
    mac_users=$(dscl . -list /Users UniqueID 2>/dev/null) || fail "Check the local user database. $mac_privacy"
    mac_local_uid=$(printf '%s\n' "$mac_users" | awk -v name="$name" 'tolower($1) == name {print $2}')
    if [ -n "$mac_local_uid" ] || id -u "$name" >/dev/null 2>&1 ||
        dscl . -read "/Users/$name" RecordName >/dev/null 2>&1; then
        account=$(dscl . -read "/Users/$name" GeneratedUID 2>/dev/null)
        [ -n "$mac_uuid" ] && [ "$account" = "GeneratedUID: $mac_uuid" ] ||
            fail "The user $name was not created by this setup. Choose a different worker user name."
        worker_uid=$(id -u "$name" 2>/dev/null) ||
            mac_incomplete_worker "The worker record for $name is incomplete."
        [ "$worker_uid" = "$mac_local_uid" ] && [ "$worker_uid" -ge 501 ] || fail 'Choose a standard local worker user.'
        groups=$(id -Gn "$name" 2>/dev/null) || fail "Check the group memberships for $name."
        case " $groups " in
            *' admin '*|*' wheel '*|*' sudo '*) fail "The user $name has administrator privileges. Choose a standard Legion worker user." ;;
        esac
        details=$(dscl . -read "/Users/$name" NFSHomeDirectory UserShell 2>/dev/null) ||
            fail "Check the local user $name. $mac_privacy"
        [ "$(printf '%s\n' "$details" | awk '/^NFSHomeDirectory: / {sub(/^NFSHomeDirectory: /, ""); print}')" = "$worker_home" ] ||
            fail "Set the home for $name to $worker_home, then run setup again."
        if [ "$action" = install ]; then
            printf '%s\n' "$details" | grep -Fxq "UserShell: ${1:-/bin/zsh}" ||
                fail "The login shell for $name is incorrect. Run uninstall for $name, then run setup again."
        fi
    fi
    [ ! -L "$worker_home" ] || fail "Use an ordinary folder in place of the link at $worker_home."
    if [ "$action" = install ] && [ -z "$account" ] && [ -e "$worker_home" ]; then
        fail "There is no worker account for $worker_home. Move the existing folder or choose a different user name."
    fi
}

mac_plan_groups() {
    mac_groups=$(dscl . -list /Groups 2>/dev/null) || fail "Check the local group database. $mac_privacy"
    mac_restricted=no
    if printf '%s\n' "$mac_groups" | grep -Fxq "$mac_ssh_group"; then mac_restricted=yes; fi
    [ "$action" = install ] && [ -z "$account" ] || return 0
    for group in admin wheel sudo; do
        printf '%s\n' "$mac_groups" | grep -Fxq "$group" || continue
        members=$(dscl . -read "/Groups/$group" 2>/dev/null) || fail "Check the local group $group. $mac_privacy"
        if printf '%s\n' "$members" | awk -v name="$name" '$1 == "GroupMembership:" {for (i=2; i<=NF; i++) if (tolower($i) == name) found=1} END {exit !found}'; then
            fail "The user $name is listed in $group. Choose a standard worker user name."
        fi
    done
}

mac_check_password() {
    # Read the record successfully before treating a missing key as absent.
    attributes=$(dscl . -read "/Users/$name" 2>/dev/null) ||
        fail "Check the password settings for $name. $mac_privacy"
    if printf '%s\n' "$attributes" | grep -Eq '^(dsAttrTypeStandard:)?AuthenticationAuthority:'; then
        password_problem="The user $name has an authentication authority."
    elif ! printf '%s\n' "$attributes" | grep -Fxq 'Password: *'; then
        password_problem="The user $name does not have an unusable password."
    else
        return 0
    fi
    if [ -z "$account" ]; then
        mac_incomplete_worker "$password_problem"
    fi
    fail "$password_problem Run uninstall for $name, then run setup again."
}

mac_create_worker() {
    if [ ! -d "$mac_receipts" ]; then
        mkdir -m 700 "$mac_receipts" 2>/dev/null || fail "Create the setup folder $mac_receipts. $mac_privacy"
    fi
    if [ -z "$mac_uuid" ]; then
        mac_uuid=$(uuidgen 2>/dev/null) || fail "Generate a directory identity for $name, then run setup again."
        # Keep the identity if creation stops before the user record exists.
        (umask 077; set -C; printf '%s\n' "$mac_uuid" >"$mac_receipt") 2>/dev/null ||
            fail "Check the setup record for $name in $mac_receipts. $mac_privacy"
    fi
    say "Creating the local user $name."
    user_record=/Users/$name
    # The first write creates the record, so reruns can identify it before it has a numeric ID.
    dscl . -create "$user_record" GeneratedUID "$mac_uuid" >/dev/null 2>&1 ||
        fail "Could not write the directory identity for $name. Run setup again. $mac_privacy"
    (
        dscl . -create "$user_record" UserShell /usr/bin/false &&
            dscl . -create "$user_record" Password '*'
    ) >/dev/null 2>&1 ||
        mac_incomplete_worker "Could not finish creating the worker record for $name. $mac_privacy"
    mac_check_password
    (
        dscl . -create "$user_record" RealName "$worker_mark" &&
            dscl . -create "$user_record" PrimaryGroupID 20 &&
            dscl . -create "$user_record" NFSHomeDirectory "$worker_home" &&
            dscl . -create "$user_record" IsHidden 1 &&
            dscl . -create "$user_record" UniqueID "$worker_uid"
    ) >/dev/null 2>&1 ||
        mac_incomplete_worker "The worker record for $name is incomplete. $mac_privacy"
    mac_lookup_worker /usr/bin/false
    [ -n "$account" ] || fail "Check the local user $name in System Settings > Users & Groups, then run setup again."
    # Check the actual group memberships before giving the worker a login shell.
    dscl . -create "$user_record" UserShell /bin/zsh >/dev/null 2>&1 ||
        fail "Could not enable the login shell for $name. Run uninstall for $name, then run setup again. $mac_privacy"
}

mac_remote_login() {
    case $(systemsetup -getremotelogin 2>/dev/null) in
        'Remote Login: On') mac_ssh_on=yes ;;
        'Remote Login: Off') mac_ssh_on=no ;;
        *) fail 'Check Remote Login in System Settings > General > Sharing, then run setup again.' ;;
    esac
}

mac_plan_remote_login() {
    if [ "$mac_create_ssh_list" = yes ]; then
        say "  Turn on Remote Login for $name only."
        return
    fi
    access_list=$(dscl . -read "/Groups/$mac_ssh_group" 2>/dev/null) ||
        fail 'Check who can use Remote Login in System Settings > General > Sharing, then run setup again.'
    directory_users=
    if printf '%s\n' "$access_list" | grep -Eq '^GroupMembers:[[:space:]]+[^[:space:]]'; then
        directory_users=$(dscl . -list /Users GeneratedUID 2>/dev/null) ||
            fail 'Check who can use Remote Login in System Settings > General > Sharing, then run setup again.'
    fi
    # The built-in admin group's directory UUID is the same on every Mac.
    printf '%s\n' "$directory_users" -- "$access_list" | awk -v name="$name" \
        -v admin="this Mac's administrators" -v admin_uuid=ABCDEFAB-CDEF-ABCD-EFAB-CDEF00000050 '
        function add(user) {
            if (!listed[tolower(user)]++) others = others ", " user
        }
        BEGIN { listed[tolower(name)] = 1 }
        $0 == "--" { reading_access_list = 1; next }
        !reading_access_list { if (NF >= 2) names[toupper($2)] = $1; next }
        $1 == "GroupMembership:" { for (i=2; i<=NF; i++) add($i) }
        $1 == "GroupMembers:" {
            for (i=2; i<=NF; i++) {
                user = names[toupper($i)]
                if (user != "") add(user)
                else unknown_user = 1
            }
        }
        $1 == "NestedGroups:" {
            for (i=2; i<=NF; i++) {
                if (toupper($i) == admin_uuid) add(admin)
                else unknown_group = 1
            }
        }
        END {
            if (unknown_user) add("other user entries on the Remote Login list")
            if (unknown_group) add("other groups on the Remote Login list")
            printf "  Turn on Remote Login for %s%s.\n", name, (others == "" ? " only" : others)
        }
    '
}

mac_install_worker() {
    if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find git >/dev/null 2>&1; then
        fail 'Git is required on REMOTE. Run xcode-select --install, approve the Command Line Tools installation, then run setup again.'
    fi
    skip Git
    read_public_key
    mac_remote_login
    mac_plan_groups
    if [ -n "$account" ]; then mac_check_password; fi
    mac_create_ssh_list=no
    mac_add_ssh=no
    if [ "$mac_restricted" = yes ]; then
        mac_add_ssh=yes
        if [ -n "$account" ]; then
            membership=$(dseditgroup -o checkmember -n /Local/Default -m "$name" "$mac_ssh_group" 2>/dev/null)
            case "$membership" in
                yes\ *) mac_add_ssh=no ;;
                no\ *) ;;
                *) fail 'Check who can use Remote Login in System Settings > General > Sharing, then run setup again.' ;;
            esac
        fi
    elif [ "$mac_ssh_on" = no ]; then
        mac_create_ssh_list=yes
        mac_add_ssh=yes
    fi
    mac_save_key=yes
    if [ -e "$worker_home" ] && manage_authorized_keys plan; then mac_save_key=no; fi
    fingerprint=$(ssh-keygen -lf "$host_key" 2>/dev/null)
    if [ -z "$account" ]; then
        worker_uid=$(printf '%s\n' "$mac_users" | awk '
            {used[$2]=1}
            END {for (uid=501; uid<60000; uid++) if (!(uid in used)) {print uid; break}}
        ')
        [ -n "$worker_uid" ] && ! id -u "$worker_uid" >/dev/null 2>&1 ||
            fail 'Check which user IDs are available on REMOTE, then run setup again.'
    fi
    if [ -z "$account" ] || [ "$mac_save_key:$mac_ssh_on:$mac_add_ssh" != no:yes:no ] || [ -z "$fingerprint" ]; then
        say 'REMOTE setup plan'
        if [ -z "$account" ]; then say "  Create the local user $name with no usable password."; fi
        if [ ! -e "$worker_home" ]; then say "  Create the home at $worker_home."; fi
        if [ "$mac_save_key" = yes ]; then say "  Set up authorized_keys for $name."; fi
        if [ "$mac_create_ssh_list" = no ] && [ "$mac_add_ssh" = yes ]; then
            say "  Add $name to the existing Remote Login list."
        fi
        if [ "$mac_ssh_on" = no ]; then mac_plan_remote_login; fi
        if [ -z "$fingerprint" ]; then say '  Generate missing SSH host keys.'; fi
        confirm 'Apply this setup on REMOTE?'
    fi
    if [ -z "$account" ]; then mac_create_worker; else skip "local user $name"; fi
    if [ ! -e "$worker_home" ]; then
        say "Creating the home for $name."
        createhomedir -c -u "$name" >/dev/null 2>&1 && [ -d "$worker_home" ] ||
            fail "Check the home for $name in System Settings > Users & Groups. $mac_privacy"
    else
        skip "home for $name"
    fi
    manage_authorized_keys save
    if [ "$mac_create_ssh_list" = yes ]; then
        say 'Creating the Remote Login list.'
        dseditgroup -o create -n /Local/Default -r 'Remote Login' "$mac_ssh_group" >/dev/null 2>&1 ||
            fail "Check the Remote Login list, then run setup again. $mac_privacy"
    fi
    if [ "$mac_add_ssh" = yes ]; then
        say "Adding $name to the Remote Login list."
        dseditgroup -o edit -n /Local/Default -a "$name" -t user "$mac_ssh_group" >/dev/null 2>&1 ||
            fail "Add $name to Remote Login in System Settings > General > Sharing, then run setup again. $mac_privacy"
    else
        skip 'worker access to Remote Login'
    fi
    if [ "$mac_ssh_on" = no ]; then
        say 'Turning on Remote Login on REMOTE.'
        systemsetup -setremotelogin on >/dev/null 2>&1
        [ "$(systemsetup -getremotelogin 2>/dev/null)" = 'Remote Login: On' ] ||
            fail 'Turn on Remote Login in System Settings > General > Sharing > Remote Login, then run setup again.'
    else
        skip 'Remote Login'
    fi
    if [ -z "$fingerprint" ]; then
        say 'Generating missing SSH host keys on REMOTE.'
        ssh-keygen -A >/dev/null 2>&1 && fingerprint=$(ssh-keygen -lf "$host_key" 2>/dev/null) ||
            fail "Check the OpenSSH ed25519 host key on REMOTE. $mac_privacy"
    fi
    show_host_steps
    say 'REMOTE setup complete.'
}

mac_uninstall_worker() {
    show_retire_steps
    if [ -n "$account" ]; then
        processes=$(ps -ax -o uid=UID -o ruid=RUID -o state=STAT 2>/dev/null) ||
            fail "Check the running processes for $name, then run uninstall again."
        if printf '%s\n' "$processes" | awk -v uid="$worker_uid" 'NR > 1 && $3 !~ /^Z/ && ($1 == uid || $2 == uid) {found=1} END {exit !found}'; then
            fail "Sign out $name. Run sudo launchctl bootout user/$worker_uid on REMOTE to stop its remaining sessions, then run uninstall again."
        fi
        mac_plan_groups
        mac_remove_ssh=no
        if [ "$mac_restricted" = yes ]; then
            members=$(dscl . -read "/Groups/$mac_ssh_group" 2>/dev/null) ||
                fail "Check who can use Remote Login in System Settings > General > Sharing. $mac_privacy"
            if printf '%s\n' "$members" | awk -v name="$name" -v uuid="$mac_uuid" '
                $1 == "GroupMembership:" || $1 == "GroupMembers:" {
                    for (i=2; i<=NF; i++) if ($i == name || $i == uuid) found=1
                }
                END {exit !found}
            '; then mac_remove_ssh=yes; fi
        fi
        say "Uninstall will remove the local user $name and all its files in $worker_home."
        if [ "$mac_remove_ssh" = yes ]; then say "Uninstall will remove $name from the Remote Login list."; fi
        confirm 'Remove the worker user and its home?'
        mac_lookup_worker
        [ -n "$account" ] || fail "Check the local user $name in System Settings > Users & Groups, then run uninstall again."
        if [ "$mac_remove_ssh" = yes ]; then
            say "Removing $name from the Remote Login list."
            dseditgroup -o edit -n /Local/Default -d "$name" -t user "$mac_ssh_group" >/dev/null 2>&1 ||
                fail "Remove $name from Remote Login in System Settings > General > Sharing. $mac_privacy"
        fi
        say 'macOS may ask to let Terminal administer the computer. Allow it so removal can finish.'
        say "Removing the local user $name and its home."
        sysadminctl -deleteUser "$name" >/dev/null 2>&1
        if id -u "$name" >/dev/null 2>&1 || dscl . -read "/Users/$name" RecordName >/dev/null 2>&1; then
            fail "Check removal of $name in System Settings > Users & Groups, then run uninstall again. $mac_privacy"
        fi
    elif [ ! -e "$worker_home" ]; then
        skip "local user and home for $name"
    fi
    if [ -e "$worker_home" ] || [ -L "$worker_home" ]; then
        if [ -n "$mac_uuid" ]; then
            fail "Check and remove the remaining home at $worker_home, then run uninstall again. $mac_privacy"
        fi
        fail "Check the folder at $worker_home before uninstall. There is no Legion setup record for it."
    fi
    if [ -n "$mac_uuid" ]; then
        rm -f "$mac_receipt" 2>/dev/null || fail "Check the setup record for $name in $mac_receipts. $mac_privacy"
    fi
    say 'Remote Login and installed tools stay available on REMOTE.'
    say 'REMOTE uninstall complete.'
}

main() {
    action=
    action_label=setup
    name=
    unset public_key
    while [ "$#" -gt 0 ]; do
        case $1 in
            --install|--uninstall)
                [ -z "$action" ] || fail 'Choose either --install or --uninstall.'
                action=${1#--}
                if [ "$action" = uninstall ]; then action_label=uninstall; fi ;;
            --user)
                [ "$#" -gt 1 ] && [ -n "$2" ] || fail 'Supply a worker user name after --user.'
                name=$2
                shift ;;
            --key)
                [ "$#" -gt 1 ] || fail 'Supply a HOST public key line after --key.'
                public_key=$2
                shift ;;
            *) fail "Use --install or --uninstall and optionally --user <name>. For setup, you can also pass --key '<public key line>'." ;;
        esac
        shift
    done
    [ "$(id -u)" = 0 ] || fail "On REMOTE, run $action_label with sudo sh from an administrator account."
    ( : </dev/tty ) 2>/dev/null || fail "Run $action_label from an interactive terminal on REMOTE."
    exec 3</dev/tty
    if [ -z "$action" ]; then
        say '1. Set up this computer as a Legion worker'
        say '2. Remove the worker user'
        ask 'Choose 1 or 2.'
        case $answer in 1) action=install ;; 2) action=uninstall ;; *) cancel ;; esac
    fi
    if [ "$action" = uninstall ]; then
        action_label=uninstall
        [ -z "${public_key+x}" ] || fail 'A HOST public key applies only to setup.'
    fi
    if [ -z "$name" ]; then
        if [ "$action" = uninstall ]; then
            ask 'Which worker user do you want to remove? [legion]'
        else
            say 'Setup creates a separate user on this computer.'
            say 'Legion signs in as that user to work away from your own files.'
            ask 'Worker user name (press Enter for legion)'
        fi
        name=${answer:-legion}
    fi
    case $name in
        root|sudo|wheel|admin) fail 'Choose a standard worker user name.' ;;
        [a-z_]*) ;;
        *) fail 'Start the worker user name with a lowercase letter or underscore.' ;;
    esac
    case $name in *[!a-z0-9_-]*) fail 'Use lowercase letters, digits, underscores or hyphens in the worker user name.' ;; esac
    [ "${#name}" -le 32 ] || fail 'Use a worker user name of up to 32 characters.'
    account=
    groups=
    worker_gid=
    remote_system=$(uname -s)
    case $remote_system in
        Linux)
            base64_decode=-d
            lookup_worker
            check_admin_groups
            case $action in install) install_worker ;; uninstall) uninstall_worker ;; esac ;;
        Darwin)
            base64_decode=-D
            mac_lookup_worker
            case $action in install) mac_install_worker ;; uninstall) mac_uninstall_worker ;; esac ;;
        *) fail 'Run remote.sh on Linux or macOS.' ;;
    esac
}

main "$@" </dev/null
