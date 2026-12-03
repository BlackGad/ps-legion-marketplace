# Owner communication and session handoff

For a result promised for later, use [pending results](pending-results.md) through collection, action and reporting on every connected channel.

Write every owner message in the [Guardian's profile](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Follow [owner notes](../../legion-personalisation/references/fields.md) and repository workflow before account choices. Report meaningful steps in two to five plain sentences that carry the business meaning: what is done or decided and what happens next, without ids or file names. The evidence (ids, counts, paths) goes in the report file the message points to. For progress, inspect handoff, commits and reports. Put open decisions first when the owner is away, right after any required Constructive Dissent warning. Send reports and owner questions as the [console and channels rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says.

A Constructive Dissent warning (see the overseer hard rules) rides in the normal update, quoted in chat channels. If the owner asked to park the request, follow [backlog intake](roadmap.md#intake-and-planning-alignment). Raise an accepted trade-off again only on new facts.

A channel message that is exactly one menu command maps to its action: `/where` the "where are we" report, `/goals` the goals listing, `/backlog` the backlog listing, `/limits` the limits readout, `/continue` continue the next action.

<a id="knowledge-gate"></a>A knowledge proposal from [Reflect](milestone-flow.md) asks the owner to keep a lesson, so it is set apart the same way as the warning: between `----` lines in the console and as a quote in chat channels, one gate per proposal. Head it **LEGION KNOWLEDGE GATE - Reflect**, then put bold labels on their own lines, each followed by one or two short plain lines: **Verdict** (new lesson, update of the named lesson, or contradiction with the named lesson, quoting both), **What we learned**, **What changes**, **Why keep it**. Talk to a person about what was learned, not like a diff. The owner's yes files it; anything else leaves it out.

<a id="waiting-gate"></a>When you stop and wait for the owner (a decision, a test bed, anything only the owner can do), the message opens with a waiting gate, set apart the same way as the warning and the knowledge gate: between `----` lines in the console and as a quote in chat channels. Head it **⏸️ STOPPED - WAITING FOR YOU**, followed in the same gate by one plain line naming exactly what is needed. Never use it while work continues. The Guardian's profile may reword the head (for example a persona form of address); the gate and its place stay.

Any Legion-launched repository session may take the lease on request, including one with no channel. If the owner declines a channel relaunch, the current holder can continue without a channel. No preset overseer account exists.

For requested destinations, resolve each ID and its bindings. Clarify ambiguous targets. Route setup and sending through `skills/legion-<kind>/SKILL.md`; stop if missing. Finish missing setup before channel handoff. The profile overrides kind defaults for tone and format; notes override the rest.

Prefer the current account when it is bound to every selected destination and required session tools are available. Otherwise name a supported bound alternate before an authorized relaunch. If the current tool is unsupported, explain and name the alternate; never silently change accounts. Disjoint bindings cannot share one launch. The launcher validates explicit choices; it never selects from prose.

After approval, handoff order is strict: write accurate handoff to disk; release the lease; launch the chosen account with explicit channels in the same repo; tell the owner where to continue; stop old-session overseer work. Launch through:

```text
legion --account <id> --tool <tool> --channel <id> [--channel <id> ...] --repo <repo>
```

The owner can also run `legion` directly. Follow the [shared launcher guide](../../legion-personalisation/references/launcher.md) for saved launches, account selection and channel defaults.

The new session takes the lease, reads handoff and confirms takeover through the channel skill. A failed launch leaves accurate handoff evidence; the old session must reacquire the lease before resuming oversight. No overlapping overseers.

Before every owner question after taking the lease, write the exact decision needed to handoff. Pre-lease questions write nothing. Ask real design, scope, API, budget or tool choices. Recommend first and explain tradeoffs briefly. Ask as the [console and channels rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says. Direct launcher invocation is authorization to launch. Simulations describe proposed actions without running them.
