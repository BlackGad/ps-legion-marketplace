# Voice messages

Agent CLIs take text and images, not audio. A voice message can be heard offline, and replies can be spoken offline. This is a recommendation: offer it, never force it.

## When to offer it

Offer once, in plain words, when the owner sends a voice message that cannot be read, or asks about voice. Install or download nothing without the owner's yes. Save the answer in the owner's notes.

## Where it lives

Everything goes in `<home>/.legion/temp/voice`: the two scripts, the uv cache (`UV_CACHE_DIR`), the Hugging Face cache (`HF_HOME`), the Whisper model in `models/` and the Kokoro files in `kokoro/`. Deleting that folder removes all of it. Nothing is installed system-wide, except ffmpeg, which the scripts call; if no Python 3.12 or newer is found, uv downloads one into its own Python folder. Once the models are downloaded, both run offline.

Needs uv and ffmpeg. If ffmpeg is missing, show the install as a hint and wait for the owner's yes.

## Hearing

1. Download the attachment with the Telegram plugin's download tool.
2. React to the message with the `react` tool, so the owner sees it was received.
3. Run `transcribe.py`. It uses faster-whisper `small` on CPU, int8, about 0.5 GB with the model. It decodes with ffmpeg, because faster-whisper's own decoder can fail.
4. Quote the heard text back in the reply, so the owner can catch a mishearing.

```sh
cd <home>/.legion/temp/voice
UV_CACHE_DIR=<home>/.legion/temp/voice/uv-cache HF_HOME=<home>/.legion/temp/voice/hf uv run --quiet transcribe.py <file>
```

```powershell
Set-Location <home>\.legion\temp\voice
$env:UV_CACHE_DIR = '<home>\.legion\temp\voice\uv-cache'; $env:HF_HOME = '<home>\.legion\temp\voice\hf'; uv run --quiet transcribe.py <file>
```

## Speaking

Speak only when the owner asks, or when their notes say so. Speech uses Kokoro-82M through kokoro-onnx: about 350 MB, Apache licence. Before the first use, ask for the yes, then download `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the kokoro-onnx GitHub release `model-files-v1.0` into `kokoro/`.

Offer a few voices as samples (for example `bf_emma`, `bm_george`, `bm_lewis`) and let the owner choose. The script speaks British English (`lang="en-gb"`); for another language, change `lang` and pick a voice of that language. Pitch below 1 lowers the voice (0.89 is about two semitones); speed below 1 slows it. These shape a manner, so offer them only when the owner wants them. Put the chosen voice and tuning in the owner's notes.

Write the spoken text as plain sentences, with no markdown or symbols, and spell out numbers where they are awkward to say. Send the `.ogg` through the reply's `files`; it arrives as an audio file, not a voice bubble. Check a new voice by transcribing the sample back.

```sh
cd <home>/.legion/temp/voice
printf '%s' "<plain text>" | UV_CACHE_DIR=<home>/.legion/temp/voice/uv-cache uv run --quiet speak_kokoro.py bf_emma <home>/.legion/temp/voice/reply.ogg 1.0 1.0
```

```powershell
Set-Location <home>\.legion\temp\voice
$env:UV_CACHE_DIR = '<home>\.legion\temp\voice\uv-cache'
'<plain text>' | uv run --quiet speak_kokoro.py bf_emma <home>\.legion\temp\voice\reply.ogg 1.0 1.0
```

Codex sessions send through the Legion sender in [send.md](send.md) with `--file <path>`.

## Not this

Built-in OS speech (Windows System.Speech) was tried: recognition returned nonsense and the voices sound robotic. Do not use it. Never clone a real person's voice without their consent; offer a similar original voice instead.

## transcribe.py

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["faster-whisper>=1.2", "requests", "numpy"]
# ///
"""Offline voice transcription: ffmpeg decodes, faster-whisper (small, CPU) transcribes."""
import subprocess
import sys
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

here = Path(__file__).parent
raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", sys.argv[1], "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True).stdout
audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
model = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(here / "models"))
segments, info = model.transcribe(audio, beam_size=5)
print(f"[{info.language} {info.language_probability:.2f}]")
print(" ".join(s.text.strip() for s in segments))
```

## speak_kokoro.py

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["kokoro-onnx>=0.4", "soundfile"]
# ///
"""Offline speech with Kokoro. Usage: speak_kokoro.py <voice> <out.ogg> [pitch] [speed] [extra ffmpeg filter] < text
pitch: <1 lowers the voice (0.89 is about two semitones); speed: <1 speaks slower."""
import subprocess
import sys
from pathlib import Path

import soundfile as sf
from kokoro_onnx import Kokoro

here = Path(__file__).parent / "kokoro"
voice, out = sys.argv[1], Path(sys.argv[2])
pitch = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
speed = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
extra = sys.argv[5] if len(sys.argv) > 5 else ""

samples, rate = Kokoro(str(here / "kokoro-v1.0.onnx"), str(here / "voices-v1.0.bin")).create(sys.stdin.read(), voice=voice, speed=speed, lang="en-gb")
wav = out.with_suffix(".wav")
sf.write(wav, samples, rate)
filters = [f"asetrate={int(rate * pitch)}", f"aresample={rate}", f"atempo={1 / pitch:.4f}"] if pitch != 1.0 else []
if extra:
    filters.append(extra)
cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav)] + (["-af", ",".join(filters)] if filters else []) + ["-c:a", "libopus", "-b:a", "48k", str(out)]
subprocess.run(cmd, check=True)
wav.unlink()
```
