"""Run INSIDE the gate's render container: the synthetic voices, spoken by the Piper voices the
stack already has. Nothing here is a person speaking. Takes a JSON file of
[{"name": "...", "lang": "te" | "hi", "text": "..."}] and writes /tmp/voices/<name>.wav."""

import json
import sys
import wave
from pathlib import Path

from piper import PiperVoice

VOICE_IDS = {"te": "te_IN-maya-medium", "hi": "hi_IN-rohan-medium"}

out = Path("/tmp/voices")
out.mkdir(exist_ok=True)
loaded = {}
for item in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")):
    lang = item["lang"]
    if lang not in loaded:
        model = next(Path("/models/voices").rglob(VOICE_IDS[lang] + ".onnx"))
        loaded[lang] = PiperVoice.load(str(model))
    path = out / (item["name"] + ".wav")
    with wave.open(str(path), "wb") as wav:
        loaded[lang].synthesize_wav(item["text"], wav)
    with wave.open(str(path), "rb") as wav:
        print(item["name"], round(1000 * wav.getnframes() / wav.getframerate()), "ms")
