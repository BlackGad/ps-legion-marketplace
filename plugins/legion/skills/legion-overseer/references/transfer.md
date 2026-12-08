# Transfer a Guardian or give a channel

## Get approval

The initiating Guardian's overseer must hold its repository lease. Check the [lease rules](takeover.md#lease-checks) and save the current handoff in the initiating repository. For a move, confirm that the destination repository is prepared and has an empty Guardian assignment. For a give, either the giver or the recipient may initiate. The recipient must have no channel. Only the initiating launch may be awake at preflight.

Use the [owner question rule](communication.md) to approve the exact operation. Name the move's Guardian and repositories or the give's channel, giver and recipient. Include the verified chat destinations and the farewell text for each affected chat. Read farewell wording from the profile of the Guardian leaving the chat. Check the channel IDs, kinds and targets against the owner settings. Keep Telegram tokens in their bot folders and Teams client secrets in the OS vault.

Show both launch plans before asking for approval. For a move, use the destination for wake and the source for fallback. For a give, show the initiating repository in both lines. Use wording like the following for a move.

- Wake keeper in project-b using claude-a.
- If recovery needs the original session, restore keeper in project-a using claude-a.

Save the approval and the exact next action in the initiating handoff.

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
  "wake": {"account": "claude-a"},
  "restore": {"account": "claude-a"}
}
```
````

For a move, list the Guardian's channel or use an empty list. For a give, set `operation` to `give`, replace `guardian` at the top level with `channel`, put giver and recipient IDs in `from` and `to`, and list only the given channel. Record the initiating Guardian and its repository in `initiator`. Give only the approved account in each of `wake` and `restore`. A move uses `to` for wake and `from` for restore. A give uses `initiator.repo` for both. Encode any farewell line breaks as JSON `\n`. Keep other values on one line and use plain command operands.

## Check and dispatch

Guardian conduct uses a local account because cutover needs access to host Legion state. When an approved wake or restore needs Teams, preflight checks the binding and vault before dispatch. If Teams is unavailable on either route, preflight refuses and records the reason in the wake log.

Run the matching command from the initiating lease holder's session. Use the account routed for the conductor and the approved operation operands.

```text
legion guardian conduct <brief> --account <conductor-account> <guardian> --from <source-repo> --to <destination-repo> --check
legion guardian conduct <brief> --account <conductor-account> --channel <id> --from <giver> --to <recipient> --check
```

On a skip or refusal, end the attempt before the handover announcement or farewell. On `ready:`, announce the handover on the console. Run the same command without `--check`. It checks again and returns when the detached conductor has registered. Keep the brief and report paths with the handoff. A `conducting:` line confirms dispatch. The result comes from the conductor and, on wake, from the new overseer. If an alternate home is required, pass its parent-of-`.legion` path as `--home` before `guardian`.

Dispatch renders the [conductor instructions](conductor.md) into `task.md` beside the brief, with exact commands for cutover and recovery. The task replaces the normal member flow. Tool controls depend on the selected account. [Claude](../../legion-claude/references/run.md#guardian-conductor) · [Codex](../../legion-codex/references/run.md#guardian-conductor) · [Copilot](../../legion-copilot/references/run.md#guardian-conductor)

A repeat that reaches the dispatch marker prints `skip: conductor dispatch (already done)`. If a new dispatch is needed, inspect the report, conductor log and current state. Check approval for the remaining work, check the chat for any ambiguous farewell, and make a new brief.
