# Offline voice setup and use

## Where it lives

Only the overseer sets this up, with the owner's yes before installing anything or downloading packages or models. All repositories share `<home>/.legion/temp/voice`. Use the [Legion home](../../legion-overseer/references/task-loop.md#run-command) for `<home>`.

Save the three Python scripts below in that folder. Keep the uv cache in `uv-cache/` (`UV_CACHE_DIR`), the Hugging Face cache in `hf/` (`HF_HOME`), Whisper models in `models/`, Kokoro files in `kokoro/` and Piper voices in `piper/`. Keep any audio you generate here. Deleting the folder removes the voice setup. Only ffmpeg and any Python uv needs to download live elsewhere. If uv cannot find Python 3.12 or newer, it can download one into its own Python folder.

All three scripts use Python through uv and call ffmpeg on Windows, macOS and Linux. Check for ffmpeg with `ffmpeg -version`. If it is missing, show the matching install hint and wait for the owner's yes.

| Platform | Install hint |
| --- | --- |
| Windows (WinGet) | `winget install --id Gyan.FFmpeg --exact` |
| macOS (Homebrew) | `brew install ffmpeg` |
| Debian or Ubuntu | `sudo apt install ffmpeg` |

For another Linux distribution, use its package manager. [FFmpeg downloads](https://ffmpeg.org/download.html)

## Hearing

Start with a local audio file. The uv inline script uses faster-whisper `small` on CPU with int8, about half a gigabyte with the model. It decodes through ffmpeg because faster-whisper's PyAV decoder can fail. Quote the heard text back to the owner.

After the packages and model are cached, add `--offline` to `uv run` and set `HF_HUB_OFFLINE=1` for offline runs. [Hugging Face offline mode](https://huggingface.co/docs/huggingface_hub/en/package_reference/environment_variables#hfhuboffline)

**POSIX shell**

```sh
cd '<home>/.legion/temp/voice'
export UV_CACHE_DIR="$PWD/uv-cache"
export HF_HOME="$PWD/hf"
uv run --quiet transcribe.py '<audio-file>'
```

**PowerShell**

```powershell
Set-Location '<home>\.legion\temp\voice'
$env:UV_CACHE_DIR = Join-Path $PWD 'uv-cache'
$env:HF_HOME = Join-Path $PWD 'hf'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = '1'
uv run --quiet transcribe.py '<audio-file>'
```

## Speaking

**Kokoro** through `kokoro-onnx` is the recommended option. The Kokoro model has an Apache 2.0 licence. The model and voices use about 350 MB, and the speech sounds close to cloud voices. Put `kokoro-v1.0.onnx` and `voices-v1.0.bin` in `kokoro/`. [kokoro-onnx release model-files-v1.0](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0)

Sample `bf_emma`, `bm_george` and `bm_lewis`. The supplied script uses British English (`lang="en-gb"`). For another language, select a matching voice and set `lang` accordingly in the local script.

**Piper** through `piper-tts` is the lighter, plainer option at about 60 to 120 MB per voice. Download the pair `<lang>/<lang_REGION>/<name>/<quality>/<voice>.onnx` and `<lang>/<lang_REGION>/<name>/<quality>/<voice>.onnx.json`. Put both files side by side directly in `piper/`, and pass the model's file name without `.onnx` as the voice. [Hugging Face rhasspy/piper-voices v1.0.0](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0)

Sample `en_GB-alba-medium`, `en_GB-alan-medium` and `en_GB-northern_english_male-medium`. For example, Alan's files are in `en/en_GB/alan/medium/`. [British English Piper voices](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0/en/en_GB)

Let the owner choose after hearing samples. Use `1.0` for normal pitch and pace. In either script, pitch below `1.0` lowers the voice (`0.89` is about two semitones). Kokoro slows down with speed below `1.0`. Piper slows down with pace above `1.0`. Transcribe a new voice sample back and compare the words before using the voice for replies.

Use the same folder and cache settings as for hearing. Each command produces an Ogg audio file. Use plain sentences with no Markdown or symbols, and spell out numbers that are awkward to say.

**POSIX shell**

```sh
printf '%s' '<plain text>' | uv run --quiet speak_kokoro.py bf_emma kokoro-sample.ogg 1.0 1.0
printf '%s' '<plain text>' | uv run --quiet speak_piper.py en_GB-alan-medium piper-sample.ogg 1.0 1.0
```

**PowerShell**

```powershell
'<plain text>' | uv run --quiet speak_kokoro.py bf_emma kokoro-sample.ogg 1.0 1.0
'<plain text>' | uv run --quiet speak_piper.py en_GB-alan-medium piper-sample.ogg 1.0 1.0
```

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

## speak_piper.py

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["piper-tts>=1.3"]
# ///
"""Offline speech with Piper. Usage: speak_piper.py <voice> <out.ogg> [pitch] [pace] < text
pitch: <1 lowers the voice (0.89 is about two semitones); pace: >1 speaks slower."""
import subprocess
import sys
import wave
from pathlib import Path

from piper import PiperVoice, SynthesisConfig

voice_name, out = sys.argv[1], Path(sys.argv[2])
pitch = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
pace = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0

voice = PiperVoice.load(str(Path(__file__).parent / "piper" / f"{voice_name}.onnx"))
rate = voice.config.sample_rate
wav = out.with_suffix(".wav")
with wave.open(str(wav), "wb") as f:
    voice.synthesize_wav(sys.stdin.read(), f, syn_config=SynthesisConfig(length_scale=pace))
filters = [f"asetrate={int(rate * pitch)}", f"aresample={rate}", f"atempo={1 / pitch:.4f}"] if pitch != 1.0 else []
cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav)] + (["-af", ",".join(filters)] if filters else []) + ["-c:a", "libopus", "-b:a", "32k", str(out)]
subprocess.run(cmd, check=True)
wav.unlink()
```
