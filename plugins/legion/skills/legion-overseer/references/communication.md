# Owner communication and session handoff

For a result promised for later, use [pending results](pending-results.md) through collection, action and reporting to the topics that ask for it.

Use [Owner communication](../../legion-personalisation/SKILL.md#owner-communication) for every owner message. Use [legion-personalisation](../../legion-personalisation/SKILL.md) for fields and owner notes, and follow repository workflow before account choices. Report meaningful steps in two to five plain sentences that carry the business meaning: what is done or decided and what happens next, without ids or file names. The evidence (ids, counts, paths) goes in the report file the message points to. For progress, inspect handoff, commits and reports. Follow the [owner communication rules](../../legion-personalisation/SKILL.md#owner-communication) for immediate receipt and follow-up.

A report for the owner includes a small diagram (flow, before and after, or branch state) in a monospace block when it makes a problem or choice clearer.

A Constructive Dissent warning (see the [overseer hard rules](../SKILL.md#identity-and-hard-rules)) rides in the normal update. If the owner asked to park the request, follow [backlog intake](roadmap.md#intake-and-planning-alignment). Raise an accepted trade-off again only on new facts.

<a id="gate-format"></a>Set each warning, knowledge gate and waiting gate between `----` lines in the Guardian's window. In a channel, quote each gate by starting each line with `> ` and keep its heading in `**bold**`, including in news. Leave a blank line between quoted gates.

Keep the recorded roadmap listing's indentation, line breaks and order. Use plain text for topic news outside any [quoted gates](#gate-format).

Use the [account limits readout](read-tools.md#account-limits) for limits replies.

<a id="knowledge-gate"></a>A knowledge proposal from [Reflect](milestone-flow.md) asks the owner to keep a lesson. Use one gate per proposal. Head it **LEGION KNOWLEDGE GATE - Reflect**. Put each label on its own line and follow it with one or two short lines. Use **Verdict** for a new lesson, an update of the named lesson or a contradiction quoting both lessons. Then use **What we learned**, **What changes** and **Why keep it**. Use plain words. The owner's yes files it.

<a id="waiting-gate"></a>Use a waiting gate when you stop and wait for the owner (a decision, a test bed, anything only the owner can do). Head it **⏸️ STOPPED - WAITING FOR YOU**, followed in the same gate by one plain line naming exactly what is needed. Never use it while work continues. The Guardian's profile may reword the waiting heading. Keep the gate and its place.

Use the [channel letter rule](../../legion-personalisation/SKILL.md#channel-letters) for follow-ups. Send the result where the owner asked for it. When a warning and a stop coincide, put the warning first, the waiting gate next, then the item's title and size. The profile never changes this order. A warning or waiting gate on its own opens the message. For a pickup, put the title and size immediately after any required gate, or first when no gate applies. When the owner is away, put open decisions before the rest of the update.

Name the chosen account before an authorized relaunch. After approval, [save the handoff](takeover.md#save-the-handoff). The owner can pick the session in Legion or use the [launcher guide](../../legion-personalisation/SKILL.md) for its short ID and account options.

## Read owner messages

Owner messages from talk topics arrive as [letters](inbox.md). Check Inbox at takeover, when a notice arrives, after a task and between waits. Answer the letter in Inbox so Post sends it back to its topic.

## Owner questions

Write one bullet for each thing you need under `## Needs you` and follow the [handoff save rule](takeover.md#save-the-handoff). Say in one line what the owner should do. Put the full question and your recommendation in indented lines below. The owner reads these bullets on the dashboard, so keep secrets out of them. Ask real design, scope, API, budget or tool choices. Explain tradeoffs briefly and follow [the question rules under Owner communication](../../legion-personalisation/SKILL.md#owner-communication) for the question, delivery and answer. Direct launcher invocation is authorization to launch. Simulations describe proposed actions without running them.

Start with the project name and a colon followed by a space if the request belongs to a project. If there is a link, put it at the end of the line as a word of its own.

```markdown
- my-project: Merge pull request 12, the new form <https://example.com/my-project/pull/12>
  Answers: Done | Not now
```

Put `Answers:` on the last indented line with one to four choices of up to 40 characters each, without backticks. The dashboard removes a link with a query part, or one joined to other marks such as `**` or backticks. Check the counts in the save reply.

On Done, check on the forge that it is merged before you go on. If it is not merged, finish the letter, then save the question again and say so. On Not now, remove the request and ask again when something changes. Never offer an answer that deletes, spends, installs or gives access. Ask for that in the window. The one exception is the retry after a [notice](task-loop.md#a-notice-about-the-result): it allows what the notice names and nothing more.
