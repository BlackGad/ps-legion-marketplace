# Speaking with Kokoro or Piper

**Kokoro** through `kokoro-onnx` is the recommended option. The Kokoro model has an Apache 2.0 licence. The model and voices use about 350 MB, and the speech sounds close to cloud voices. Put `kokoro-v1.0.onnx` and `voices-v1.0.bin` in `kokoro/`. [kokoro-onnx release model-files-v1.0](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0)

Sample `bf_emma`, `bm_george` and `bm_lewis`. The supplied script uses British English (`lang="en-gb"`). For another language, select a matching voice and set `lang` accordingly in the local script.

**Piper** through `piper-tts` is the lighter, plainer option at about 60 to 120 MB per voice. Download the pair `<lang>/<lang_REGION>/<name>/<quality>/<voice>.onnx` and `<lang>/<lang_REGION>/<name>/<quality>/<voice>.onnx.json`. Put both files side by side directly in `piper/`, and pass the model's file name without `.onnx` as the voice. [Hugging Face rhasspy/piper-voices v1.0.0](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0)

Sample `en_GB-alba-medium`, `en_GB-alan-medium` and `en_GB-northern_english_male-medium`. For example, Alan's files are in `en/en_GB/alan/medium/`. [British English Piper voices](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0/en/en_GB)

Use `1.0` for normal pitch and pace. In either script, pitch below `1.0` lowers the voice (`0.89` is about two semitones). Kokoro slows down with speed below `1.0`. Piper slows down with pace above `1.0`.

Use the [voice shell](setup.md#voice-shell). Each command produces an Ogg audio file. Use plain sentences, leave out Markdown and symbols, and spell out numbers that are awkward to say.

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
