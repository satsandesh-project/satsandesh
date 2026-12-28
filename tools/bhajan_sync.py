"""Time a bhajan's lyrics against its recording, for bhajan karaoke sessions.

The recording is a lead singer who leaves a pause after each line for everyone to sing it back.
The lyrics file has one row per line THE LEAD SINGS, in order, each with roughly when it starts
(to within about a second), for example:

    0:01.5 Daya Karo Shiva Gangadhari
    0:12.9 Daya Karo Shiva Gangadhari
    0:24.5 Krupa Karo Shiva Hey Tripurari

Each line is timed word by word inside its own stretch of the recording, so one bad line cannot
push the others off. The "you" line after it is not detected: it is the same words with the same
timing, moved into the pause. The output is the JSON that /sing-admin accepts.

Runs on a laptop, not on the server. Needs ffmpeg, and:
    pip install torch torchaudio git+https://github.com/MahmoudAshraf97/ctc-forced-aligner.git
The first run downloads a model of about 1.2 GB (released for non-commercial use).

    python tools/bhajan_sync.py song.mp3 lyrics.txt out.json --title "Daya Karo" --lang hin

Do not commit recordings or lyrics you have no right to publish.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MODEL = "MahmoudAshraf/mms-300m-1130-forced-aligner"
LANGUAGES = {"hin": "hi", "tel": "te", "eng": "en", "san": "sa"}
LINE = re.compile(r"^(\d+):(\d{1,2}(?:\.\d+)?)\s+(.+)$")
PUNCTUATION = re.compile(r"^[\W_]+$")
LEAD_IN_S = 0.15  # a line shows just before its first word


def parse_lyrics(text: str) -> list[tuple[float, str]]:
    """(approximate start in seconds, words) for each line the lead sings."""
    lines = []
    for number, raw in enumerate(text.splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith("#"):
            continue
        match = LINE.match(row)
        if not match:
            raise ValueError(f"line {number}: expected 'm:ss words', got {row!r}")
        start = int(match[1]) * 60 + float(match[2])
        words = " ".join(w for w in match[3].split() if not PUNCTUATION.match(w))
        if not words:
            raise ValueError(f"line {number}: no words")
        if lines and start <= lines[-1][0]:
            raise ValueError(f"line {number}: starts before the line above")
        lines.append((start, words))
    if not lines:
        raise ValueError("the lyrics file has no lines")
    return lines


def windows(starts: list[float], length: float) -> list[tuple[float, float]]:
    """Where to listen for each line: the first half of the time until the next one (the other
    half is the sing-back), with a little room on both sides."""
    found = []
    for i, start in enumerate(starts):
        end = start + (starts[i + 1] - start) / 2 + 0.5 if i + 1 < len(starts) else length
        found.append((round(max(0.0, start - 0.7), 2), round(min(end, length), 2)))
    return found


def add_sing_back(leads: list[dict], length: float) -> list[dict]:
    """After each lead line, the same words with the same flow, halfway to the lead's next line.
    The last line gets one only if the recording has room left for it."""
    out = []
    for i, lead in enumerate(leads):
        lead = dict(lead)
        if i + 1 < len(leads):
            limit = leads[i + 1]["t"] - 0.05
            shift = (leads[i + 1]["t"] - lead["t"]) / 2
        else:
            limit = length
            shift = lead["end"] - lead["t"] + 0.3
            if lead["end"] + shift > length:
                out.append(lead)
                break
        lead["end"] = round(min(lead["end"], lead["t"] + shift - 0.05), 2)

        def moved(x: float, shift: float = shift, limit: float = limit) -> float:
            return round(min(x + shift, limit), 2)

        out.append(lead)
        out.append(
            {
                "t": moved(lead["t"]),
                "end": moved(lead["end"]),
                "phase": "you",
                "text": lead["text"],
                "words": [{"t": moved(w["t"]), "e": moved(w["e"])} for w in lead["words"]],
            }
        )
    return out


def align_leads(recording: Path, lines: list[tuple[float, str]], length: float, lang: str):
    import torch
    from ctc_forced_aligner import (
        generate_emissions,
        get_alignments,
        get_spans,
        load_alignment_model,
        load_audio,
        postprocess_results,
        preprocess_text,
    )

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, tokenizer = load_alignment_model(device, MODEL, dtype=torch.float32)
    leads = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, ((_, text), (a, b)) in enumerate(
            zip(lines, windows([s for s, _ in lines], length), strict=True)
        ):
            clip = str(Path(tmp, f"{i}.wav"))
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", str(a), "-t", str(b - a)]
                + ["-i", str(recording), "-ac", "1", "-ar", "16000", clip],
                check=True,
            )
            wave = load_audio(clip, model.dtype, model.device)
            emissions, stride = generate_emissions(model, wave, batch_size=4)
            tokens, starred = preprocess_text(text, romanize=True, language=lang)
            segments, scores, blank = get_alignments(emissions, tokens, tokenizer)
            spans = get_spans(tokens, segments, blank)
            times = postprocess_results(starred, spans, stride, scores)
            if len(times) != len(text.split()):
                sys.exit(f"could not time every word of: {text}")
            words = [{"t": round(w["start"] + a, 2), "e": round(w["end"] + a, 2)} for w in times]
            leads.append(
                {
                    "t": round(max(0.0, words[0]["t"] - LEAD_IN_S), 2),
                    "end": words[-1]["e"],
                    "phase": "lead",
                    "text": text,
                    "words": words,
                }
            )
            print(f"{leads[-1]['t']:7.2f}  {text}", flush=True)
    return leads


def length_of(recording: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
        + [str(recording)],
        check=True,
        capture_output=True,
        text=True,
    )
    return round(float(out.stdout), 2)


def main() -> None:
    ap = argparse.ArgumentParser(description="Time a bhajan's lyrics against its recording.")
    ap.add_argument("recording", type=Path)
    ap.add_argument("lyrics", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--title", required=True)
    ap.add_argument("--lang", default="hin", choices=sorted(LANGUAGES))
    args = ap.parse_args()

    lines = parse_lyrics(args.lyrics.read_text(encoding="utf-8-sig"))
    length = length_of(args.recording)
    if lines[-1][0] >= length:
        sys.exit("a line starts after the recording ends")
    leads = align_leads(args.recording, lines, length, args.lang)
    song = {
        "title": args.title,
        "language": LANGUAGES[args.lang],
        "duration_s": length,
        "lines": add_sing_back(leads, length),
    }
    args.output.write_text(json.dumps(song, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"saved {args.output} ({len(song['lines'])} lines)")


if __name__ == "__main__":
    main()
