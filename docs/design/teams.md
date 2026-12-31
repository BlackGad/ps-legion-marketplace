# Microsoft Teams

The [Teams skill](../../plugins/legion/skills/legion-teams/SKILL.md) provides a [channel from a skill](post.md#a-channel-from-a-skill).
Post starts its program in a private Python environment. The Teams SDK handles Socket Mode, messages, reactions and the member list.
The program calls Microsoft Graph for channels and history. [Setup and permissions](../../plugins/legion/skills/legion-teams/references/connect.md)

## Pairing and membership

- The account is the bot, identified by a hash of its client ID. The place is the team. The writer is the owner's Entra object ID.
- The [Connect page](post.md#pairing) sends `client_id`, `tenant_id` and `client_secret` together in `secrets`. Post keeps all three in the system safe.
- The program accepts a fresh code in a plain new post in the tenant's team. It checks the channel against the team's primary channel ID. A second channel named General cannot stand in for it.
- For the [one-person rule](../../plugins/legion/skills/legion-teams/references/connect.md#before-you-start), the bot reads the member list for the primary channel at pairing, on connection and on renewal. It checks again before reading further if Teams reports a new member or the bot sees a post by someone else. It refuses any result other than one complete page containing just the writer. The owner sets the team's privacy in Teams.
- The owner confirms the sender and team in Legion. To replace a refused key, use [Options](post.md#changing-a-skill-channels-options). The program signs in for a bot token without opening Socket Mode. Legion checks that the bot is the same. A missing permission is a channel problem.

## Topics and commands

The [channel manifest](../../plugins/legion/skills/legion-teams/channel.json) offers topics mode only. General is the place outside named topics.
Each named topic uses a standard channel. There is no command menu.

| Command | Effect |
| --- | --- |
| `topic_add` | Return the saved channel ID, reuse a free standard channel with the same name or create one. Save its ID before answering so a retry can find it |
| `topic_update` | Rename the channel by its saved ID |
| `topic_delete` | Free the channel for reuse and leave its posts in Teams. Until another topic uses it, live messages there get “Nobody reads this topic.” |
| `mode_update` | Acknowledge without changing Teams |

Names lose forbidden characters and fit 50 characters. An empty name becomes “Topic”.
If General, another topic or a channel of the wrong type already uses the name, creation tries a numbered suffix.

## Threads and delivery

A thread consists of a first post and its replies. The first post's ID is the thread root.

- **To Teams.** A reply entry's `message` names the Teams message that brought the letter. The program looks up its root in that channel. If the root is unknown, it tries the given ID as the root. News has no `message` and starts a post.
- **From Teams.** A reply names the last known Legion message in its thread as `answers` only if its numeric ID is smaller than the owner's original message ID, even for an edit. This lets Post find the session that wrote it, even when two threads are active in one channel.
- **Long text.** Each piece stays in the thread. The program returns the IDs it received, including after a partial send. An uncertain delivery is `unconfirmed`. A reaction targets the individual message. [Text and reactions](../../plugins/legion/skills/legion-teams/references/formats.md)

## Reading and catching up

Only the paired writer in the paired team can bring a letter. Plain words can count as the owner's words.
Quotes, forwards and text of uncertain origin count as information. Each edit brings the full text at the edit time with a new ID and the original message ID in `edits`. Post uses the original ID for replies and reactions.
If an edit removes the text or adds an attachment, the bot sends it as information to end the earlier order and asks for plain text.
The bot accepts standard emoji and asks for text instead of pictures, GIFs or files. Unknown channels get the same answer as deleted topics.

Socket Mode does not replay missed messages. The first connection starts with an empty history. On later starts and whenever Socket Mode renews or restores a connection, the program checks General and its topic channels for missed posts and replies.
It combines renewals close together. A permanent loss of one region stops reading at once. Otherwise all regions have two minutes to be ready again.
It uses the time in Microsoft Graph's first response for each history check. It reads the previous ten minutes again for late posts, starting no earlier than the first full second after pairing or assigning the channel to a topic. It handles older messages first, ahead of new live traffic.

The private `state.json` holds team and channel IDs, topic mappings, thread roots, the last Legion message per thread, recent message IDs and the start and last check times per channel. Before sending a new edit, the program saves its time, version ID and a digest of the text and the forwarding and attachment flags. It holds no message text.
The program records a message as brought after Post answers. It checks IDs before bringing a message again because Graph's HTML can differ from the live text.
If an edit matches the latest digest, the program skips it once Post has answered. While the answer is missing, it retries with the saved ID and time even if the copy has a different timestamp. An older edit that arrives late counts as information.

## Live evidence

Tried with a real bot in a private team, on one Mac and a phone:

- Pairing, the member check and the owner's words worked through Legion. An update kept the pairing.
- Posts arrived without a mention in about a second. Replies reached the session that wrote in the thread.
- Emoji, lists and Markdown answers with code kept their layout. Reactions appeared. A picture got an answer.
- A new topic made a channel, a topic took over an existing channel, and a rename followed in Teams.
- Posts written while Legion was stopped arrived once and in order after the start. The connection came back after the Mac slept.

On Linux, pairing, a post, an answer in the thread and a linked reply were tried.
The new edit handling and the check when someone joins have not been tried live. Files, a mention of the bot, two computers and Windows remain untried.
The [program tests](../../tests/python/legion/test_teams_part.py) use a fake network.
