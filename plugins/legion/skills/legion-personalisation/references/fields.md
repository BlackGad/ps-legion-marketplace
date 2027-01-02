# Settings fields

Use the [remember guide](remember.md) to save durable owner choices. Read `~/.legion/configuration/notes.md` before selecting accounts, dispatching, communicating or knowledge work; an overseer with a context pack follows the pack ([rule](../../legion-overseer/SKILL.md#follow-pack)). Follow stated models, exclusions, account purposes, reviewer and worker order, careful-use choices and paid-use approval. Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and when to pass a model. Re-read after edits. Current owner instructions win. Scripts never parse notes.


| Field | Operational consumer and purpose |
| --- | --- |
| `$schema` | The Python settings writer normalizes the stable editor URL; runtime uses the bundled schema. |
| `schemaVersion` | Status checks the bundled runtime format. |
| `reread_hours` | Turn-end hook interval for overseers. Use a nonnegative integer. The default is 2 hours. Zero disables periodic rereads and still allows rereads for owner edits. |
| `finished_letter_days` | Days that finished letters can be read. A whole number from 1 to 365, default 3. Only the owner changes it, on the Options page of `legion`. |
| `service_port` | Local service port from 1024 to 65535 that browsers allow. Saving under Options → Service → Port restarts the service through its login entry. An empty field lets the system choose. A taken or blocked port leaves the service stopped and Status shows the error. |
| `swagger`, `redoc` | Whether the service shows the API pages on this computer. Both default to true. Only the owner changes them, under Options → Service. |
| `tool_options` | The owner's choices for tool options, by role and tool: `tool_options.<role>.<tool>.<option>`. Member start reads them. Only the owner changes them, on the Options page of `legion`. |
| `member_mode` | `Full access` or `Limited` supplies `mode` to local members of every tool that offers it. Custom omits the field and uses each tool's choice. Saved member modes accept the same two words. The owner changes Access under Local members on the Options page. |
| `agents[].id` | Account operations, `legion --account <id>` and member runs select the account by id. |
| `agents[].tool` | Tool discovery chooses account, Foundry and launch adapters. |
| `agents[].configDir` | The account launch, Foundry adapters and root installer select the account folder. Use a concrete folder, never `default`. For a fixed profile without a plugin, this path only identifies the account. |
| `agents[].command` | Optional. The account's own CLI program for a local subscription account. Set it in the account record with the owner's approval. |
| `agents[].worker` | Omit for local or set to `local`. Use `container` for the packaged default or `container:<name>` for an environment approved in the host repository. Both use a dedicated container profile. Follow the [named container rules](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#named-container-base). For SSH, name an enrolled alias. Qualify SSH aliases named `local` or `container` with `ssh:`. |
| `agents[].provider.kind` | Foundry runner selects provider dispatch; only Foundry is implemented. |
| `provider.endpoint` | Foundry adapters connect to the selected HTTPS host. |
| `provider.default` | Foundry adapters select the default deployment. |
| `provider.deployments[].name` | Foundry picker and adapters use wire deployment IDs. |
| `provider.deployments[].model` | The model-mapping adapter maps model IDs. |
| `provider.deployments[].alias` | The alias adapter maps supported aliases. |
| `workers[].version` | Deploy records the verified Legion version. Status uses it for the worker and its accounts. |

## Check settings

Never save secrets. Check each edit against the bundled schema. For a read-only check, run `legion status --json`. Check top-level `ok`, then read `data.issues` for each problem and its fix. A successful exit means the command built its report.

For a roster alone, use `legion account list`. Put `--home <home>` before the verb to select another home.

Use the stable editor URL `https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json` or omit `$schema`. Explain unknown fields and make only corrections the owner requests. Do not invent defaults or copy sample preferences. Use [create.md](create.md) for setup and [notes-template.md](notes-template.md) for headings. Follow the [remember guide](remember.md) for stated models, exclusions, purposes, careful/paid-use choices, notifications, knowledge location and durable lessons. Tone, format and voice go in the Guardian's profile. Put unfinished requested work and “Finish my legion setup” under Finish later. Add no consent or status properties. The agent repairs prose references after account changes and reports unresolved wording.

For tool operations read `skills/legion-<agent.tool>/SKILL.md`; stop if missing.

## Account setup

Create a local account with `legion account add <tool>`. A tool with a profile variable or folder option gets a fresh folder at `~/.legion/agents/<id>`. Never read credentials or test sign-in. Only the owner logs in, using the printed `legion account signin <id>` command to open the tool with its selected or fixed profile. Use the matching tool's account guide for commands.

A local account whose tool declares a plugin needs a registered marketplace and an enabled Legion plugin in its recorded config folder. Use [setup and approval](create.md) for missing CLIs, a missing registration or a disabled plugin. Use the update flow to change versions.

For an SSH account, follow the [remote account commands](create.md#ssh-worker-accounts) and the [Remote workers checklist](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers).
