# Transfer a Guardian or give a channel

## Get approval

The initiating Guardian's overseer must hold its repository lease. Check the [lease rules](takeover.md#lease-checks) and save the current handoff in the initiating repository. For a move, confirm that the destination repository is prepared and has an empty Guardian assignment. For a give, either the giver or the recipient may initiate. The recipient must have room for the channel kind. Only the initiating launch may be awake at preflight.

Use the [owner question rule](communication.md) to approve the exact operation. Name the move's Guardian and repositories or the give's channel, giver and recipient. Include the verified destinations, the farewell text for each affected chat, and where and on which accounts the initiator will wake or be restored. Read farewell wording from the profile of the Guardian leaving the chat. Check the channel IDs, kinds and targets against the owner settings. Keep tokens in the sender's own files. Save the approval and the exact next action in the initiating handoff.

## Prepare the brief

Create a fresh `<home>/.legion/temp/transfers/<stamp>/brief.md` for each dispatch. Use the parent of `.legion` as the home. Include one fenced JSON block with the exact operands and the observed initiating launch ID. Leave `report.md` beside the brief for the conductor to write. The move example uses POSIX paths. On Windows use absolute paths such as `C:/repos/project-a`.

````markdown
# Approved Guardian move

The owner approved moving keeper from project-a to project-b.

```json
{
  "operation": "move",
  "guardian": "keeper",
  "from": "/repos/project-a",
  "to": "/repos/project-b",
  "initiator": {
    "guardian": "keeper",
    "launch_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "repo": "/repos/project-a",
    "account": "claude-a"
  },
  "channels": [
    {
      "id": "main",
      "kind": "telegram",
      "target": "123",
      "farewell": "I am moving to project-b.\nI will check in from there."
    }
  ],
  "wake": {"repo": "/repos/project-b", "account": "claude-a"},
  "restore": {"repo": "/repos/project-a", "account": "claude-a"}
}
```
````

For a move, list every channel the Guardian owns, or use an empty list. For a give, set `operation` to `give`, replace `guardian` at the top level with `channel`, put giver and recipient IDs in `from` and `to`, and list only the given channel. Keep the actual initiating Guardian in `initiator.guardian`. For a give, both wake and restore use the initiating repository. Encode any farewell line breaks as JSON `\n`. Keep other values on one line and use plain command operands.

## Check and dispatch

Run the matching command from the initiating lease holder's session. Use the account routed for the conductor and the approved operation operands.

```text
legion guardian conduct <brief> --account <conductor-account> <guardian> --from <source-repo> --to <destination-repo> --check
legion guardian conduct <brief> --account <conductor-account> --channel <id> --from <giver> --to <recipient> --check
```

On a skip or refusal, end the attempt before the handover announcement or farewell. On `ready:`, announce the handover on the console. Run the same command without `--check`. It checks again and returns when the detached conductor has registered. Keep the brief and report paths with the handoff. A `conducting:` line confirms dispatch. The result comes from the conductor and, on wake, from the new overseer. If an alternate home is required, pass its parent-of-`.legion` path as `--home` before `guardian`.

## Conductor cutover

The generated `task.md` gives the exact commands and replaces the normal member flow. Tool controls are applied where supported. Use the tool's conductor reference for the limits. [Claude](../../legion-claude/references/run.md#guardian-conductor) · [Codex](../../legion-codex/references/run.md#guardian-conductor) · [Copilot](../../legion-copilot/references/run.md#guardian-conductor)

1. Send `legion guardian notify <brief> farewell`. The sender rechecks the approved bindings and records an attempt before sending to each chat. Record every outcome. An unconfirmed send stops the cutover before sleep. Check the chat before any new approved send.
2. Use the exact `guardian sleep` command from the task. It can stop only the approved launch ID and waits for it and its receivers to clear.
3. Use the exact forward `guardian transfer`. All affected participants and their receivers must be stopped for ownership to change.
4. Write the transfer outcome to `report.md` before running the exact `guardian wake` with `--report`. Wake only the initiator. Append the wake outcome after the command returns.
5. Send `legion guardian notify <brief> report` to the still-matching bindings and report the outcome on the conductor console. Keep the file and console result if a chat send fails. Record the per-chat outcome.

Use a plain summary as the first line of the report. Wake includes that line in the first prompt. Make `## Result` the first section. Put a complete short outcome on its first line, at most 3500 characters. Report delivery uses complete lines up to that limit, so keep the important facts first. Put longer evidence under `## Details`.

```markdown
Keeper moved to project-b.

## Result
Keeper moved to project-b.
Keeper woke and took the lease in project-b.

## Details
- Farewell delivery and message ID for each approved chat.
- Actual assignments or channel ownership and awake states.
- Any refusal, uncertainty or exact recovery command still needed.
- Result delivery and message ID or failure for each approved chat.
```

## Recovery

Run the task's exact `legion status` and forward and reverse `guardian transfer --check` commands. Use status for awake states and current channel owners. The paired checks use both endpoints directly, even from the brief folder.

- Retry a refusal once only when it is known to have changed nothing and the inspected state permits that same command. A sleep refusal leaves the transfer pending.
- An interrupted move can leave the Guardian assigned at both endpoints. Both checks can be ready. Finish with the approved forward command if safe, or use the approved reverse command to restore the source.
- Reverse only a confirmed mutation with all affected participants asleep and the approved bindings still matching. The transfer checks do not verify chat targets. If the conductor cannot establish the bindings or launch state, leave the exact command and evidence for the overseer to check. Never stop an unexpected launch to roll back. If wake returns before a lease is confirmed, establish whether that launch is still active before taking recovery action.
- When the original assignment is safe and the initiator is asleep, write the recovery result and wake the initiator with the task's restore command. Append the outcome. If the source has no assignment or the wake is unsafe, leave the facts and exact next command in the report.
- A brief with a dispatch marker cannot start a second conductor. A repeat that reaches the marker prints `skip: conductor dispatch (already done)`. After inspecting the report, conductor log and current state, make a new brief if a new dispatch is needed. Check approval for the remaining work and resolve any ambiguous farewell before attempting another send.

When reporting, state what actually changed, what remains awake, every refusal and the exact next recovery command if one is needed. Finish on the console and through `notify report` on the verified channels that still match.
