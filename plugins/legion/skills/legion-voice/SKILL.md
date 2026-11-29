---
name: legion-voice
description: Use when the owner asks about hearing voice messages, getting spoken replies, or using audio on any channel, or sends a voice message that cannot be read.
---

# Voice

Offer offline hearing and speech once, in plain words, when the owner asks about voice or sends a voice message you cannot read. This skill gives recommendations. Only the overseer sets up voice, and only after the owner's yes to any install or download. Save whether the owner wants voice, the chosen voice and any tuning in their notes.

Use the channel's own guidance to receive an audio file or send a reply. To hear a local file, use faster-whisper and quote the words you heard back to the owner so they can correct them.

Recommend Kokoro for speech that sounds close to cloud voices. Offer Piper if the owner wants something lighter and plainer. Offer a few samples and let the owner choose. Offer pitch and pace changes if they want the voice to sound a certain way. Check a new voice by transcribing a sample back.

Speak when the owner asks or their notes say to. Write plain sentences without Markdown or symbols. Spell out numbers when they would be awkward to say.

Leave built-in OS speech such as Windows System.Speech out of the setup. In testing it returned nonsense for recognition and sounded robotic. Never clone a real person's voice without their consent. Offer a similar original voice instead.

The same setup works on Windows, macOS and Linux. Every repository's overseer shares the voice folder at `<home>/.legion/temp/voice`. See [setup and use](references/audio.md) for the commands and scripts.
