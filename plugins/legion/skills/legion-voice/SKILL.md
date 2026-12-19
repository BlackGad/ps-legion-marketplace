---
name: legion-voice
description: Use when the owner sends a voice message, asks about offline voice, or requests voice transcription or spoken replies on any channel.
---

# Voice

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, stop before checking the voice folder or opening audio. Follow the [member contract](../legion-member/SKILL.md) and report the request to the overseer.

The overseer handles offline voice directly. Get the owner's yes before any install or download, including fetching audio yourself. Do not clone a real voice or use built-in OS speech such as Windows System.Speech.

## Start, use and finish

1. Follow [owner communication](../legion-personalisation/SKILL.md#owner-communication) for the Guardian's profile and the owner's notes. Use the active channel's skill by name to find the incoming audio. For a queued message, use the voice attachment's path. If the audio is unusable, continue with a usable caption or ask for text or a caption.
2. Use [setup](references/setup.md) to check the shared voice folder and prerequisites only when there is a usable file to transcribe, the owner asks for setup, or the owner or profile allows a spoken reply. If setup is missing, name the missing work and recommend Whisper for hearing or Kokoro for speech in one approval question. Continue in text if the owner declines.
3. To hear a message, [transcribe the local audio with Whisper](references/hearing.md). Quote the words you heard back to the owner before acting. If the transcript is empty or the printed language probability is below 0.5, ask for a clearer recording or text and wait for it.
4. To prepare a permitted spoken reply, recommend Kokoro and offer Piper as the lighter choice. Use [speaking](references/speaking.md) for samples and pitch or pace changes. Transcribe a new voice sample and compare it with the input. Let the owner choose after hearing the samples, with one question at a time, and save the choice in the Guardian's profile. Models and installs stay shared in the voice folder. Tell the owner spoken replies arrive as audio files. Use the active channel's skill by name for file delivery or share the local file for playback.

## Stop and verification

- [ ] Setup and generated audio are in the shared voice folder. The owner approved any missing work before it began.
- [ ] The owner received the transcript as heard. Any spoken reply was requested or allowed by the profile and used a checked voice.
