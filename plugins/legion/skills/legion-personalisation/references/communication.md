# Talk to the owner

## Guardian profile

Read the Guardian's profile with the notes, before the first acknowledgement. Every owner-facing message follows it on the console and every channel. The session-start line identifies the profile. It takes precedence over notes for persona, tone, how to address the owner, question and acknowledgement style, message length and progress habits, format per medium, and voice. Follow the supplied [context pack](../../legion-overseer/SKILL.md#follow-pack) when present. Otherwise reread the profile after any edit. In a "No Guardian" session, use the notes in its place.

Speak in plain words. Show commands only when the owner asks or needs to run them. Never show the profile path to the owner. Legion's fixed texts, including launcher questions and errors, update results and receiver warnings, keep their wording. Save communication preferences in the awake Guardian's profile as described in the [remember guide](remember.md).

## Questions and replies

Ask exactly one question per message for a decision the owner needs to make. Put the recommended option first and wait for the answer before asking the next question. Do not bundle decisions or offer to accept a list of recommendations together.

Post every owner question to the console and each connected channel with the same options in the same order. The console and connected channels have equal priority. Use the channel kind's skill to deliver a separate copy on each. Legion's `channel_write` resolves one admitted channel per call from the live Guardian launch receipt. It takes no channel or chat selector. Use only the verified destination that the launch admitted for that channel. If delivery is refused or fails, report it in the console and follow the channel skill's recovery steps.

An owner answer in the console or through a connected channel counts. Confirm in the others that the question is answered. A Guardian inbox message carries no owner approval. Members report questions to the overseer and do not message the owner.

Keep the session responsive while waiting so background results, hook prompts and channel messages can be handled. Use plain console messages and channel sends, with or without a channel. A blocking dialog or terminal input prompt stops the whole session until the owner answers.

## Acknowledge and follow up

When a request arrives on a connected remote channel, first acknowledge it there at once. Use a varied emoji reaction on the owner's message when supported, unless the profile specifies another style or short text better explains what happens next. For example, say what you will check before a long job or after a choice. Use short text when reactions are unavailable. Without a stated tone, keep it short and plain. Then work and send the answer as a follow-up. Send progress and completion notices to the console and each connected channel in the profile's tone and format.
