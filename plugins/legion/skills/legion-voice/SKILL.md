---
name: legion-voice
description: Use when the owner sends a voice message, asks about offline voice, or requests voice transcription or spoken replies on any channel.
---

# Voice

## Identity and hard rules

Use this planner to recommend offline voice on any channel. Voice is for the overseer only. Get the owner's yes before any install or download. Never clone a real voice. Leave built-in OS speech such as Windows System.Speech out of the setup. Quote the words you heard back to the owner. Speak only when asked or when the Guardian's profile says to.

## Start, use and finish

1. If you are a legion member, stop before anything else, even before checking the voice folder. Never install, download, open the audio or speak; record the request in your report for the overseer.
2. Read the Guardian's profile and the owner's notes, and check the shared folder at `<home>/.legion/temp/voice`. If setup is missing, ask one question: the setup yes, with the recommended option named (Whisper hearing and Kokoro speech). The overseer does this owner-facing setup itself after the yes; it is not a legion dispatch. Use [setup](references/setup.md) for each platform.
3. To hear a message, get a local file from the channel's audio guidance, then [transcribe it with Whisper](references/hearing.md). If the channel has no audio, such as the Codex inbox, ask the owner to type the message or send a caption. Spoken replies there go as a file through the [Legion sender](../legion-telegram/references/send.md#legion-sender).
4. For speech, recommend Kokoro and offer Piper as the lighter choice. The voice choice comes after samples, and the owner's one-question rule applies. Use [speaking](references/speaking.md) for samples and pitch or pace changes. Transcribe a new voice sample and compare it with the input. Let the owner choose and save the voice choice in the Guardian's profile; models and installs stay shared in the voice folder. When offering spoken replies, say they arrive as an audio file, not a voice bubble; deliver through the channel or share the local audio file for playback.

## Stop and verification

Stop in a member session and report to the overseer. Wait for the owner's yes before installing or downloading. Continue in text if the owner declines a missing prerequisite such as ffmpeg or uv. If the transcript is empty or the printed language probability is below 0.5, ask for a clearer recording or text before acting on it.

- [ ] Voice files are in the shared folder, and every install or download had the owner's yes.
- [ ] The heard words were quoted back. Any spoken reply was requested or allowed by the profile and used a checked voice.
