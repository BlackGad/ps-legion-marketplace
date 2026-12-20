# SSH workers

**Status: partly built.** The REMOTE setup scripts (`remote.ps1`, `remote.sh`),
`legion remote deploy`, `legion remote remove` and `legion account add --remote`
are built. `legion remote setup` and the parts marked **Not built** below are
designed and not built.

**HOST** is the machine that runs Legion and the overseer. **REMOTE** is the
Windows, Linux or macOS machine that runs members for it under a dedicated
worker login. The mechanism of enrollment, deploy and the SSH protocol is in
[SSH worker preparation and protocol](../../DESIGN.md#ssh-worker-preparation-and-protocol);
the owner's steps are in [Remote workers](../reference.md#remote-workers).

## Three stages

| Stage | Command | Runs on | Leaves behind |
| --- | --- | --- | --- |
| Connect | `legion remote setup <alias>` (**Not built**) | HOST, guiding the owner on both machines | `ssh <alias>` signs in to the worker login with a key and no prompt |
| Prepare the login | `remote.ps1` or `remote.sh` as administrator | REMOTE | A standard worker login with SSH on and HOST's public key in its `authorized_keys` |
| Enroll and prepare | `legion account add <tool> --remote <alias>`, `legion remote deploy <alias>` | HOST, over SSH | The worker record in Legion settings, Legion and the tool on the worker login |

`remote setup` owns the first stage and drives the second: it prints the
REMOTE command for the owner to run. It stops where enrollment starts. It
writes no Legion settings and adds no worker record, so it needs no new
settings field. `account add --remote` and `remote deploy` keep their plans,
identity checks and approvals unchanged; they start from an alias that
already works.

## Connect a remote: `legion remote setup`

**Not built.**

### Intent

Today an owner preparing a remote finds their SSH public key, carries it to
REMOTE and writes the SSH alias by hand. An owner who has never used SSH keys
does not know where the key is. `legion remote setup <alias>` takes that
owner from nothing to `ssh <alias>` working, on each of the three systems,
with one flow:

- Legion finds or creates the key on HOST and prints the REMOTE command with
  the public key already inside it.
- The owner runs that command on REMOTE as its administrator and approves the
  script's plan there.
- Legion writes the alias on HOST, the owner compares the host key
  fingerprint, and Legion tests the sign-in and names the next step.

### Owner's steps

```mermaid
sequenceDiagram
    actor Owner
    participant HOST as HOST: legion remote setup build-box
    participant REMOTE as REMOTE: remote.ps1 / remote.sh

    HOST->>HOST: Find a usable key in ~/.ssh
    HOST->>Owner: No key: plan to create one. Apply? [y/N]
    Owner->>HOST: y
    HOST->>Owner: Windows, Linux or macOS? Worker user name?
    Owner->>HOST: Answers
    HOST->>Owner: One REMOTE command with the public key inside
    Owner->>REMOTE: Run it as administrator
    REMOTE->>Owner: Plan. Approve?
    Owner->>REMOTE: Yes
    REMOTE->>Owner: Addresses and host key fingerprint
    HOST->>Owner: Address of REMOTE?
    Owner->>HOST: Address shown on REMOTE
    HOST->>Owner: Plan: add Host build-box to ~/.ssh/config. Apply? [y/N]
    Owner->>HOST: y
    HOST->>REMOTE: First SSH contact, key only
    REMOTE-->>Owner: OpenSSH shows the host key fingerprint
    Owner->>HOST: yes, only if it matches REMOTE's
    HOST->>REMOTE: Sign-in test without prompts
    HOST->>Owner: SSH to build-box works. Next: legion account add <tool> --remote build-box
```

### The command

`legion remote setup <alias>` takes only the alias, which follows Legion's
name rule (lowercase letters, digits and hyphens). Everything else is a
question, because the owner must be at the keyboard to run the REMOTE
command and compare the fingerprint. Without a terminal (closed input, an
agent's shell) it changes nothing and says:
`Run legion remote setup build-box in your own terminal; it asks you questions.`
The overseer gives the owner that line in place of running it, as it does for
`legion container lock`.

Each step checks before it acts and prints `skip: <what> (already done)` when
there is nothing to do. HOST changes use the shared approval shape: one plan,
`Apply? [y/N]`, and only `y` or `yes` approves.

1. **OpenSSH client.** Setup needs `ssh` and `ssh-keygen` on HOST. If one is
   missing it shows how to add it for HOST's system and stops; it installs
   nothing.
2. **Key.** If `~/.ssh/config` already has a `Host <alias>` entry, setup
   uses its `IdentityFile`. Otherwise it uses `~/.ssh/id_ed25519` when that
   key opens without a passphrase. When there is no such key, the plan
   creates one with `ssh-keygen -t ed25519` and an empty passphrase, so
   Legion can sign in unattended, at `~/.ssh/id_ed25519`, or at
   `~/.ssh/legion_ed25519` if `id_ed25519` exists with a passphrase.
   `ssh-keygen` writes both files and sets their permissions.
3. **REMOTE command.** Setup asks for the REMOTE system and the worker user
   name (Enter for `legion`) and prints one line to run there as
   administrator. The line carries the public key's type and data, without
   its comment, so it holds only characters that are safe inside single
   quotes in PowerShell and `sh`:

   ```powershell
   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.ps1))) -Install -UserName legion -PublicKey 'ssh-ed25519 AAAA...'
   ```

   ```sh
   curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh -s -- --install --user legion --key 'ssh-ed25519 AAAA...'
   ```

   Linux and macOS get the same `remote.sh` line; for macOS setup adds the
   two notes the Mac needs most (Command Line Tools for Git, and Remote Login
   in System Settings if macOS blocks the terminal). Setup then waits for the
   owner to press Enter once REMOTE setup has finished.
4. **Alias.** Setup asks for the address REMOTE printed and shows the entry
   it will append to `~/.ssh/config`:

   ```sshconfig
   Host build-box
       HostName 192.0.2.10
       User legion
       IdentityFile ~/.ssh/id_ed25519
       IdentitiesOnly yes
   ```

   After the owner approves, setup appends the entry and reads the effective
   configuration with `ssh -G build-box`. If an earlier entry (for example a
   `Host *` block) wins over one of these values, it names the setting and
   asks the owner to move `Host build-box` above that block.
5. **Fingerprint.** Setup tells the owner that SSH will show REMOTE's host
   key fingerprint and to type `yes` only if it matches the one REMOTE setup
   printed. It then runs one key-only SSH connection to the alias with the
   terminal attached and the remote command `exit`. Password and
   keyboard-interactive sign-in are off for this connection, so the owner is
   never asked for the worker's password. OpenSSH itself asks about the host
   key and records it in `known_hosts`; the owner can also paste REMOTE's
   fingerprint at that prompt and OpenSSH compares it.
6. **Sign-in test.** Setup runs Legion's existing system probe over the
   alias with Legion's fixed SSH options: no prompts and a trusted host key
   required. It passes when the worker answers and reports the system the
   owner chose. Setup ends with one result line and the next step:

   ```text
   SSH to build-box works (linux, user legion).
   Next: legion account add <tool> --remote build-box
   ```

### What HOST changes and what it never does

Setup changes HOST only in these ways, each after the owner's yes:

- It creates one key pair in `~/.ssh` with `ssh-keygen`, when no usable key
  exists.
- It appends one `Host <alias>` entry to `~/.ssh/config`, creating the file
  if missing.
- OpenSSH adds REMOTE's host key to `known_hosts` when the owner accepts it
  at OpenSSH's own prompt.

Setup never:

- reads the private key's contents, prints them, copies them or sends them
  anywhere; only the `.pub` line leaves HOST, inside the printed command;
- edits or removes an existing line in `~/.ssh/config` or `known_hosts`;
- accepts a host key for the owner or turns off host key checks;
- sends a password, or asks for one;
- installs OpenSSH or anything else;
- runs anything on REMOTE beyond `exit` and Legion's read-only system probe;
- writes Legion settings, enrolls the worker or prepares accounts.

REMOTE changes happen only in the setup script, after the administrator
approves its plan there.

### REMOTE scripts

**Not built:** `remote.ps1` takes `-PublicKey '<line>'` and `remote.sh`
takes `--key '<line>'`. With it, the script checks the line with the same
rules it uses for a pasted key and skips the paste prompt; a bad line stops
with the same message. Every other question and approval stays. Its closing
steps tell the owner to return to `legion remote setup` on HOST and enter one
of the addresses shown. Without the parameter, each script works alone as
today: it asks for the key and prints the `~/.ssh/config` entry to write by
hand.

### Rerun and repair

Running `legion remote setup <alias>` again checks each stage in order and
acts only where something is missing or broken:

- When the alias already signs in, setup prints `skip:` for each step, the
  result line and the next step. It changes nothing.
- When the entry exists, setup reuses its `HostName`, `User` and
  `IdentityFile`, asks nothing about them, and goes to the first failing step.
- When the entry exists with values that differ from the owner's answers,
  setup names the differing setting and asks the owner to edit it by hand
  or choose another alias. It never rewrites the entry.
- When REMOTE rejects the key, setup prints the REMOTE command again.
  Running the script again on REMOTE skips finished work and adds the key.

### Failure messages

Each failure is one plain line that says what to do, followed by
`Nothing changed.` when nothing did.

| Situation | Message |
| --- | --- |
| No terminal | `Run legion remote setup build-box in your own terminal; it asks you questions.` |
| Alias breaks the name rule | `Use lowercase letters, digits and hyphens for the alias, starting with a letter.` |
| `ssh` or `ssh-keygen` missing on HOST | `Add the OpenSSH client on this machine, then run setup again.` and how to do it for HOST's system |
| An earlier entry wins over the new one | `Another entry in your SSH config sets User for build-box first; move Host build-box above it.` |
| The entry differs from the answers | `Host build-box in ~/.ssh/config uses another address; edit its HostName line or choose another alias.` |
| Connection times out | `REMOTE did not answer at 192.0.2.10. Check the address, that REMOTE is awake, and its firewall.` and, for Windows, the Public network hint REMOTE setup printed |
| Host key changed | `REMOTE's host key differs from the one this machine trusts. If REMOTE was reinstalled, compare the new fingerprint, then run ssh-keygen -R 192.0.2.10 and setup again.` |
| Owner declines the host key | `The host key was not accepted. Compare it with the fingerprint REMOTE printed, then run setup again.` |
| Key rejected | `REMOTE rejected the key. Run this on REMOTE as administrator, then run setup again:` and the REMOTE command |
| Probe sees another system | `build-box answers as macos, not linux. Check the address, then run setup again.` |
| The login prints text on connection | The existing probe message about silencing shell startup files |

### Enrollment points back to setup

**Not built:** when `legion account add <tool> --remote <alias>` or
`legion remote deploy <alias>` cannot connect and `~/.ssh/config` has no
`Host <alias>` entry, the failure line ends with
`Run legion remote setup <alias> to connect this machine to the worker.`
Its other connection messages stay as they are. A working alias that comes
from elsewhere (a system-wide config, a DNS name) keeps working: the hint
appears only on failure.

### Docs that change with it

When setup is built, the Windows, Linux and macOS guides lead with
`legion remote setup <alias>` and keep the manual key and config steps as
the path for using a script alone. The README's remote quick start becomes
the one command. The [host checklist](../reference.md#host-checklist) starts
after setup.
