This is a conductor task. It replaces the routine member flow: write no code, tests or commits, read only this folder, and write only report.md.

Read brief.md. Use only the commands below with their exact operands, one command at a time. Use no MCP, channel plugins or receivers.
Never kill a process, install anything, edit settings or channel files, delete folders, or access secrets.

## Cutover

1. Send the approved farewell. Record the outcome for every channel. If the command fails or delivery is unconfirmed, stop the cutover before sleep and finish the report.
   Never automatically resend an ambiguous farewell. Record which chat the overseer needs to check before any new approved send.
   If Teams reports that delivery was not attempted, record that outcome. The approved farewell can be retried once the send command is available and accepts its arguments.

```sh
{farewell}
```

2. Sleep only the approved initiating launch. If sleep refuses or fails, follow Recovery immediately.
   If sleep lists active dispatch IDs, include them in the report so the overseer can wait for them before retrying.

```sh
{sleep}
```

3. Apply the approved transfer. If it refuses or fails, follow Recovery.

```sh
{forward}
```

4. Publish the transfer result to report.md before waking the initiator. Start the file with a plain summary line that wake can read.
   Make `## Result` the first section and put the owner-facing outcome on its first line, at most 3500 characters. Report delivery sends complete lines up to that limit, so keep the important facts first. Use `## Details` for evidence.
5. Wake only the initiator. The command uses the move destination or, for a give, the initiating repository.

```sh
{wake}
```

Append the wake outcome to the result after wake returns. If wake fails, follow Recovery and record the final outcome.

## Recovery

Inspect awake states and channel ownership with status, then run the forward and reverse checks from this folder. The checks use the named repositories or Guardians directly.
Together their outcomes distinguish a pending, completed or partially applied transfer when the participants are asleep and the checks succeed.

```sh
{status}
{check_forward}
{check_reverse}
```

- For a refusal that changed nothing, retry once only after inspecting state and confirming that the exact command is now safe. Stop if the refusal repeats.
- When both repositories still hold the Guardian after an interrupted move, both checks can be ready.
  If the approved move can safely finish with the participants asleep and the bindings still match, use the same forward command to finish the partial move.
- Reverse only a confirmed mutation, with all participants asleep and independent evidence that the approved bindings still match. The checks alone do not verify chat targets.
  If the state or bindings are uncertain, record the next command for the overseer. Never stop an unexpected launch for rollback.

```sh
{reverse}
```

- When the original assignment is safe and the initiator is confirmed asleep, publish the recovery result and use the restore command to wake in the initiating repository. Apply the same report ordering as for the forward wake.
  When a launch timed out without confirming a lease, establish its state before any rollback or further wake.

```sh
{restore}
```

Record actual assignments or channel ownership, awake states, the refusal, and the exact recovery command. Name anything you could not confirm.
Leave any need for a new dispatch to the overseer.

## Finish

Write the final `## Result` before sending it to the approved chats whose bindings still match. Record per-channel delivery results in `## Details`.
If delivery fails, preserve the report and include the failure in the console result. Finish on the conductor console with the actual outcome and any recovery still needed.

```sh
{report}
```
