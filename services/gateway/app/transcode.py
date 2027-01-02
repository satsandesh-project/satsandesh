"""Week 14, low-bandwidth mode: compress voice to Opus before it is stored.

Two kinds of audio cross the wire to a phone on a weak network:

- the sender's own recording (`POST /media`). The browser's recorder already makes Opus, but at
  whatever rate it chooses (often 32 to 128 kbps), and another client may send WAV or MP3.
- the spoken translation the render service makes (a WAV, about 45 KB for each second).

Both can be re-encoded here as mono Opus at `VOICE_BITRATE_KBPS` (20 by default): a 30-second note
is about 75 KB, against 100 to 500 KB for a recording and well over a megabyte for the WAV.
Recordings are left as sent unless `VOICE_COMPRESS_ENABLED` (off: speech recognition reads them).

**Compressing must never lose a voice note.** ffmpeg missing, a file ffmpeg cannot read (a test's
fake bytes, a truncated upload), a timeout, or a result that is not smaller: each returns None and
the caller stores the bytes it was given, unchanged.

**The bytes are not trusted.** ffmpeg is told which container to read (the declared format), so it
does not pick a decoder by looking at the content, and may open only local files. At most
`MAX_PARALLEL` ffmpeg processes run at once, so a burst of uploads does not take the whole machine;
a note that cannot get a turn within `TURN_WAIT_SECONDS` is stored as uploaded. Waiting and
running together stay under the 30 seconds the database lets a transaction sit idle (app/db/base.py),
because the render path compresses inside one.

The container is kept where the AI pipeline expects it: a WebM stays a WebM and an Ogg stays an Ogg
(`app/ai_audio.py` maps those), WAV and MP3 recordings become Ogg Opus, and a rendering becomes a
WebM so a browser plays it the way it plays the recorder's output.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings

logger = logging.getLogger(__name__)

# stored format -> (the format it becomes, ffmpeg's muxer, the file extension)
_OUTPUT = {
    "webm_opus": ("webm_opus", "webm", ".webm"),
    "ogg_opus": ("ogg_opus", "ogg", ".ogg"),
}
_UPLOAD_TARGET = {
    "webm_opus": "webm_opus",
    "ogg_opus": "ogg_opus",
    "wav_pcm16": "ogg_opus",
    "mp3": "ogg_opus",
}
# Re-encode Opus only to save at least a tenth.
_WORTH_IT = 0.9
_INPUT_SUFFIX = {"webm_opus": ".webm", "ogg_opus": ".ogg", "wav_pcm16": ".wav", "mp3": ".mp3"}
# ffmpeg's demuxer for each declared format: what it reads is what the upload said it is.
_DEMUXER = {"webm_opus": "matroska", "ogg_opus": "ogg", "wav_pcm16": "wav", "mp3": "mp3"}
MAX_PARALLEL = 2
TURN_WAIT_SECONDS = 5.0
_turns = threading.BoundedSemaphore(MAX_PARALLEL)


@dataclass(frozen=True)
class Compressed:
    data: bytes
    format: str


def compress_voice(
    data: bytes, source_format: str, *, target: str | None = None
) -> Compressed | None:
    """The same audio as smaller Opus, or None to keep what was given.

    `target` forces the output format (a rendering becomes "webm_opus"); by default it follows the
    table in the module docstring. Without `target` this is someone's own recording, which is
    compressed only if `VOICE_COMPRESS_ENABLED`."""
    settings = get_settings()
    if not data or (target is None and not settings.VOICE_COMPRESS_ENABLED):
        return None
    out_format = target or _UPLOAD_TARGET.get(source_format)
    suffix = _INPUT_SUFFIX.get(source_format)
    if out_format not in _OUTPUT or suffix is None:
        return None
    ffmpeg = shutil.which(settings.FFMPEG_BIN)
    if ffmpeg is None:
        logger.warning("ffmpeg not found (%s): voice is stored uncompressed", settings.FFMPEG_BIN)
        return None
    _, muxer, extension = _OUTPUT[out_format]

    with tempfile.TemporaryDirectory(prefix="sat-voice-") as work:
        source = Path(work) / f"in{suffix}"
        result = Path(work) / f"out{extension}"
        source.write_bytes(data)
        command = [
            ffmpeg, "-nostdin", "-v", "error", "-y",
            "-protocol_whitelist", "file", "-f", _DEMUXER[source_format], "-i", str(source),
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "libopus", "-b:a", f"{settings.VOICE_BITRATE_KBPS}k",
            "-vbr", "constrained", "-application", "voip",
            "-f", muxer, str(result),
        ]  # fmt: skip
        if not _turns.acquire(timeout=TURN_WAIT_SECONDS):
            logger.warning("voice compression is busy: storing as uploaded")
            return None
        try:
            done = subprocess.run(
                command,
                capture_output=True,
                timeout=settings.VOICE_COMPRESS_TIMEOUT_SECONDS,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning("voice compression did not run (%s): storing as uploaded", exc)
            return None
        finally:
            _turns.release()
        if done.returncode != 0 or not result.is_file():
            return None
        smaller = result.read_bytes()

    # Opus already at or near this rate comes back about the same size: keep the original rather
    # than re-encode it for a few bytes (every pass costs a little quality). Anything that changes
    # format (a WAV, an MP3) is always worth it.
    if not smaller or (out_format == source_format and len(smaller) > len(data) * _WORTH_IT):
        return None
    return Compressed(data=smaller, format=out_format)
