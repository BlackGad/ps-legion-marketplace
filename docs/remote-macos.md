# Prepare a Mac as a remote worker

**HOST** runs Legion and the overseer. **REMOTE** is the Mac worker.

Run this command on the Mac (REMOTE) from an administrator's terminal.

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh -s -- --install --user legion
```

1. On HOST, use an existing SSH key or create one with `ssh-keygen -t ed25519`. For a new key, accept the default path and leave the passphrase empty so Legion can connect unattended. Keep the private key on HOST.

   Copy the public key on HOST. If you use a key at a different path, use its `.pub` file.

   - Windows PowerShell: `Get-Content $HOME\.ssh\id_ed25519.pub | Set-Clipboard`
   - macOS: `pbcopy < ~/.ssh/id_ed25519.pub`
   - Linux: `cat ~/.ssh/id_ed25519.pub` and copy the line it prints.

2. Paste the entire public key line from the HOST `.pub` file when the script asks. Review and approve the plan. Setup creates a Standard user with its own home, a zsh login shell and no usable password. It hides the user from the login window. If Remote Login is off and there is no access list, setup creates a list with only the worker before turning it on. If a list exists, setup adds the worker as needed and keeps the other entries. When the plan turns on Remote Login, it names the worker and the other users who will get access. The plan shows **other user entries on the Remote Login list** if it cannot identify every user entry. It mentions this Mac's administrators if the admin group is listed and flags any other groups on the list. If Remote Login is already on for all users, setup keeps that setting.
3. If setup reports that Git is missing, run `xcode-select --install` on REMOTE and approve the Command Line Tools installation before running setup again. If macOS blocks the terminal from turning on Remote Login, turn it on in **System Settings → General → Sharing → Remote Login**, then run setup again. [Apple's Command Line Tools guide](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools/) · [Apple's Remote Login guide](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac)
4. On HOST, use the printed address and user name to configure the `build-box` SSH alias. Use the private key that matches the public key you pasted. Run `ssh build-box` and compare the ED25519 fingerprint with the one printed on REMOTE before accepting it. Check that SSH reaches the worker shell without a password prompt, then close the session. Choose a tool from the [supported placements](reference.md#member-placement) and add the account using the [HOST checklist](reference.md#host-checklist).

Omit `-s -- --install --user legion` to choose the action and name from the prompts. If you already have the script on the Mac, run `sudo sh remote.sh --install --user legion`.

## Remove the worker login

After retiring the worker on HOST, sign out the worker on REMOTE. If uninstall reports that processes are still running, run `sudo launchctl bootout user/<uid>` on REMOTE with the numeric user ID printed by the script, then run uninstall again. Review and confirm removal of the account and all files in its home. macOS may ask to let Terminal administer the computer. Allow it so removal can finish. [HOST checklist](reference.md#host-checklist)

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh -s -- --uninstall --user legion
```

Removal checks that setup created the account. If the account is gone but its home remains, inspect and remove the leftover folder, then rerun uninstall to clear the setup record. If macOS still blocks removal, give the terminal **Full Disk Access**. Remote Login and Command Line Tools stay available.

## Manual setup

Create a **Standard** user in **System Settings → Users & Groups** and install Git as above. Turn on **Remote Login** in **System Settings → General → Sharing**. If access is limited to selected users, add the worker to that list. Sign in as the worker and add the HOST public key as its own line in `~/.ssh/authorized_keys`. Set mode `700` on `~/.ssh` and mode `600` on `authorized_keys`. On REMOTE, get the ED25519 fingerprint with `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. If the host key is missing, run `sudo ssh-keygen -A` first. Verify the connection from HOST as in step 4. To remove a manually created worker, adjust its Remote Login access and delete the worker from **Users & Groups**. [Apple's account removal guide](https://support.apple.com/en-tm/guide/mac-help/mchlp1557/mac)

If the Mac sleeps, check whether HOST can still reach it. Use **Wake for network access** if available, or keep the Mac awake while it serves as a worker. [Apple's sleep and wake settings](https://support.apple.com/en-ie/guide/mac-help/mchle41a6ccd/mac)

After a FileVault restart, the worker becomes reachable once a user authorized for FileVault unlocks the disk. [Apple's FileVault guide](https://support.apple.com/guide/security/sec8447f5049/web)
