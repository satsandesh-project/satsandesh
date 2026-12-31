"""Week 14, low-bandwidth mode: voice is stored as small Opus (app/transcode.py).

The plan's "done when": a 30-second voice note is about 90 KB or less. Most tests here run the real
ffmpeg (the CI job installs it) and skip where it is missing; the "never lose a note" cases do not
need it.
"""

import shutil
import subprocess
import threading
import time
import uuid

import pytest

from app import media as media_module
from app import transcode
from app.config import get_settings
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.transcode import compress_voice

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
LIMIT = 90_000  # bytes: the plan's budget for 30 seconds


@pytest.fixture(autouse=True)
def recordings_are_compressed(monkeypatch):
    """Off by default; most of these tests are about what happens when it is on."""
    monkeypatch.setattr(get_settings(), "VOICE_COMPRESS_ENABLED", True)


def _make(tmp_path, name: str, codec_args: list[str], seconds: int = 30) -> bytes:
    """Thirty seconds of a voice-like mix (a tone plus noise), at a generous rate or as raw PCM."""
    out = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"sine=f=220:d={seconds},volume=0.5",
            "-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:a=0.05",
            "-filter_complex", "amix=inputs=2", *codec_args, str(out),
        ],
        check=True,
    )  # fmt: skip
    return out.read_bytes()


@pytest.fixture
def webm_128k(tmp_path):
    return _make(tmp_path, "rec.webm", ["-c:a", "libopus", "-b:a", "128k"])


@pytest.fixture
def wav(tmp_path):
    return _make(tmp_path, "rec.wav", ["-ar", "22050", "-ac", "1", "-c:a", "pcm_s16le"])


def _decodes(tmp_path, data: bytes, suffix: str) -> bool:
    path = tmp_path / f"check{suffix}"
    path.write_bytes(data)
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], check=False
    )
    return done.returncode == 0


def _upload(client, data: bytes, fmt: str = "webm_opus"):
    return client.post("/media", params={"format": fmt, "duration_ms": 30000}, content=data)


def _user(db_session):
    user = DbUser(name="Alice", preferred_language="te", role="elder")
    db_session.add(user)
    db_session.flush()
    return user


# --- the compression itself -------------------------------------------------------------------


@needs_ffmpeg
def test_a_30_second_recording_is_under_the_budget_and_still_plays(webm_128k, tmp_path):
    result = compress_voice(webm_128k, "webm_opus")

    assert result is not None and result.format == "webm_opus"
    assert len(webm_128k) > 400_000, "the source was a generous rate"
    assert len(result.data) <= LIMIT, f"{len(result.data)} bytes for 30 s"
    assert _decodes(tmp_path, result.data, ".webm")


@needs_ffmpeg
def test_a_wav_recording_becomes_ogg_opus(wav, tmp_path):
    result = compress_voice(wav, "wav_pcm16")

    assert result is not None and result.format == "ogg_opus"
    assert len(wav) > 1_000_000 and len(result.data) <= LIMIT
    assert _decodes(tmp_path, result.data, ".ogg")


@needs_ffmpeg
def test_a_rendering_becomes_webm_opus(wav):
    result = compress_voice(wav, "wav_pcm16", target="webm_opus")
    assert result is not None and result.format == "webm_opus" and len(result.data) <= LIMIT


@needs_ffmpeg
def test_opus_that_is_already_small_is_left_alone(webm_128k):
    once = compress_voice(webm_128k, "webm_opus")
    assert once is not None
    assert compress_voice(once.data, "webm_opus") is None, "no second pass for nothing"


@needs_ffmpeg
def test_bytes_ffmpeg_cannot_read_are_kept_as_sent():
    assert compress_voice(b"pretend-this-is-real-webm-opus-bytes", "webm_opus") is None


def test_the_switch_and_a_missing_ffmpeg_keep_the_bytes(monkeypatch):
    sample = b"x" * 10
    settings = get_settings()
    monkeypatch.setattr(settings, "VOICE_COMPRESS_ENABLED", False)
    assert compress_voice(sample, "webm_opus") is None
    monkeypatch.setattr(settings, "VOICE_COMPRESS_ENABLED", True)
    monkeypatch.setattr(settings, "FFMPEG_BIN", "definitely-not-a-real-binary")
    assert compress_voice(sample, "webm_opus") is None
    assert compress_voice(b"", "webm_opus") is None
    assert compress_voice(sample, "aac") is None, "a format it does not know"


def test_a_timeout_keeps_the_bytes(monkeypatch):
    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1)

    monkeypatch.setattr("app.transcode.subprocess.run", slow)
    monkeypatch.setattr("app.transcode.shutil.which", lambda name: "/usr/bin/ffmpeg")
    assert compress_voice(b"x" * 10, "webm_opus") is None


# --- off by default: recognition reads the recording as it was made -----------------------------


def test_recordings_are_not_compressed_unless_switched_on():
    assert type(get_settings()).model_fields["VOICE_COMPRESS_ENABLED"].default is False


@needs_ffmpeg
def test_with_the_switch_off_a_recording_is_stored_as_sent_and_a_rendering_is_not(
    client, db_session, login_as, monkeypatch, webm_128k, wav
):
    monkeypatch.setattr(get_settings(), "VOICE_COMPRESS_ENABLED", False)
    login_as(_user(db_session))

    body = _upload(client, webm_128k).json()

    assert get_media_storage().get(body["uri"].removeprefix("media:")) == webm_128k
    rendering = compress_voice(wav, "wav_pcm16", target="webm_opus")
    assert rendering is not None and len(rendering.data) <= LIMIT


# --- the upload route --------------------------------------------------------------------------


@needs_ffmpeg
def test_an_uploaded_recording_is_stored_small_and_served_back_small(
    client, db_session, login_as, webm_128k, tmp_path
):
    login_as(_user(db_session))

    body = _upload(client, webm_128k).json()
    fetched = client.get(f"/media/{body['uri'].removeprefix('media:')}")

    assert body["format"] == "webm_opus" and body["duration_ms"] == 30000
    assert fetched.status_code == 200 and fetched.headers["content-type"] == "audio/webm"
    assert len(fetched.content) <= LIMIT < len(webm_128k)
    assert _decodes(tmp_path, fetched.content, ".webm")
    row = db_session.get(MediaObject, uuid.UUID(body["uri"].removeprefix("media:")))
    assert row.size_bytes == len(fetched.content), "the row says what is stored, not what was sent"


@needs_ffmpeg
def test_a_wav_upload_is_reported_as_ogg_opus(client, db_session, login_as, wav):
    login_as(_user(db_session))

    body = _upload(client, wav, "wav_pcm16").json()
    fetched = client.get(f"/media/{body['uri'].removeprefix('media:')}")

    assert body["format"] == "ogg_opus"
    assert fetched.headers["content-type"] == "audio/ogg" and len(fetched.content) <= LIMIT


@needs_ffmpeg
def test_retrying_the_same_upload_is_still_one_copy(client, db_session, login_as, webm_128k):
    login_as(_user(db_session))

    first = _upload(client, webm_128k).json()
    second = _upload(client, webm_128k).json()

    assert first["uri"] == second["uri"]
    assert db_session.query(MediaObject).count() == 1


def test_fake_bytes_are_still_stored_exactly_as_sent(client, db_session, login_as):
    login_as(_user(db_session))
    audio = b"not audio at all"

    body = _upload(client, audio).json()

    assert get_media_storage().get(body["uri"].removeprefix("media:")) == audio
    assert body["format"] == "webm_opus"


# --- the bytes are not trusted, and the machine is not to be swamped (review of #268) ----------


@needs_ffmpeg
def test_ffmpeg_reads_only_the_container_the_upload_declared(wav):
    """A WAV sent as WebM is not quietly sniffed and decoded as a WAV."""
    assert compress_voice(wav, "wav_pcm16") is not None
    assert compress_voice(wav, "webm_opus") is None


def _ffmpeg_that(monkeypatch, run):
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(transcode.subprocess, "run", run)


def test_every_input_is_forced_to_its_demuxer_and_to_local_files(monkeypatch):
    commands = []

    def run(command, **_):
        commands.append(command)
        raise OSError("not really running")

    _ffmpeg_that(monkeypatch, run)
    declared = {"webm_opus": "matroska", "ogg_opus": "ogg", "wav_pcm16": "wav", "mp3": "mp3"}
    for source_format, demuxer in declared.items():
        compress_voice(b"x", source_format)
        before_input = commands[-1][: commands[-1].index("-i")]
        assert before_input[-4:] == ["-protocol_whitelist", "file", "-f", demuxer]


def test_no_more_than_two_ffmpeg_processes_run_at_once(monkeypatch):
    lock, running, most = threading.Lock(), [0], [0]

    def run(command, **_):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.1)
        with lock:
            running[0] -= 1
        raise OSError("not really running")

    _ffmpeg_that(monkeypatch, run)
    threads = [threading.Thread(target=compress_voice, args=(b"x", "mp3")) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert most[0] == transcode.MAX_PARALLEL == 2


def test_a_note_that_gets_no_turn_is_stored_as_uploaded(monkeypatch):
    ran = []
    _ffmpeg_that(monkeypatch, lambda command, **_: ran.append(command))
    monkeypatch.setattr(transcode, "TURN_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(transcode, "_turns", threading.BoundedSemaphore(1))
    assert transcode._turns.acquire()

    assert compress_voice(b"x", "mp3") is None
    assert ran == []


def test_waiting_and_running_fit_inside_the_database_idle_limit():
    """The render path compresses inside a transaction, which the database kills at 30 s."""
    default = type(get_settings()).model_fields["VOICE_COMPRESS_TIMEOUT_SECONDS"].default
    assert transcode.TURN_WAIT_SECONDS + default < 30


def test_an_upload_is_not_compressed_inside_a_transaction(
    client, db_session, login_as, monkeypatch
):
    open_transaction = []

    def watch(data, source_format):
        open_transaction.append(db_session.in_transaction())

    monkeypatch.setattr(media_module, "compress_voice", watch)
    login_as(_user(db_session))
    db_session.commit()

    assert _upload(client, b"a recording").status_code == 200
    assert open_transaction == [False]
