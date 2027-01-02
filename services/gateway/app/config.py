import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _split_csv(value: object) -> object:
    # pydantic-settings decodes list-typed env vars as JSON by default (e.g.
    # CORS_ORIGINS=["a","b"]), which is unfriendly to hand-edit in a .env
    # file. NoDecode below skips that JSON step so this validator can parse
    # the plain comma-separated form documented in .env.example instead.
    if isinstance(value, str):
        return [origin.strip() for origin in value.split(",") if origin.strip()]
    return value


def _json_map(value: object) -> object:
    # A JSON object in the environment, where an EMPTY value (what docker-compose hands over for an
    # unset `${VAR:-}`) means "none". NoDecode below skips pydantic-settings' own JSON step, which
    # would reject the empty string before this runs.
    if isinstance(value, str):
        return json.loads(value) if value.strip() else {}
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_ENV: str = "dev"
    PORT: int = 8000

    # DATABASE_URL and JWT_SECRET are required (no default) but not wired up
    # to anything yet — nothing connects to Postgres, and app/auth.py is
    # still the Week 2 stub. They're declared now, deliberately, so the
    # people adding real auth and the database next week have a single
    # place to read these values from, rather than each inventing their own
    # env-var name. Required-with-no-default is also what makes the
    # fail-loudly-at-startup behavior below possible in the first place.
    DATABASE_URL: str
    JWT_SECRET: str

    # Week 3 Phase 7: required-with-no-default, same fail-loud-at-startup
    # reasoning as DATABASE_URL/JWT_SECRET above — a one-time-generated
    # VAPID keypair (see README.md's "Configuration" section for the
    # `vapid --gen` process), never generated at runtime. VAPID_SUBJECT is
    # the `mailto:`/`https:` contact URL the VAPID spec requires in every
    # push request's JWT `sub` claim.
    VAPID_PRIVATE_KEY: str
    VAPID_PUBLIC_KEY: str
    VAPID_SUBJECT: str

    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: Annotated[list[str], NoDecode, BeforeValidator(_split_csv)] = Field(
        default_factory=list
    )

    # Week 4 Phase 8: how long a sender can undo a just-sent message before
    # app/undo.py's scheduled fan-out delivers it for real. See app/undo.py
    # for the in-memory scheduler this drives.
    UNDO_WINDOW_SECONDS: int = 30

    # Week 6: media storage (voice-note uploads, app/media.py). Required,
    # no default -- same fail-loud-at-startup reasoning as DATABASE_URL/
    # JWT_SECRET above, and deliberately never a hardcoded path here: the
    # real directory is an infrastructure choice (a mounted Docker volume
    # in docker-compose.yml, a plain local folder for bare development),
    # not something this file should silently pick on anyone's behalf. A
    # wrong value here doesn't corrupt anything (app/media_storage.py's
    # LocalDiskMediaStorage creates the directory on first use if it's
    # missing) but does mean every upload lands somewhere nobody chose on
    # purpose -- exactly the failure mode requiring this be set explicitly
    # avoids.
    MEDIA_STORAGE_ROOT: str
    # 2 MiB default: generous headroom over a 30-second Opus voice note's
    # real size (~100KB, see app/media_storage.py's module docstring for
    # the estimate and its basis) -- a 10-minute note would still fit --
    # while still bounding worst-case memory/disk use per upload.
    # Overridable per-deployment; unlike MEDIA_STORAGE_ROOT this has a
    # sane default and getting it wrong fails loudly per-request (413),
    # not at startup, so it doesn't need the same required-with-no-default
    # treatment.
    MEDIA_MAX_UPLOAD_BYTES: int = 2 * 1024 * 1024

    # Week 14, low-bandwidth mode: audio is compressed to Opus before it is stored (app/transcode.py),
    # so a 30-second note is about 75 KB instead of 100 to 500. 20 kbps mono is clear speech and
    # about as low as the plan allows (16 to 24). If ffmpeg is missing, or cannot read the bytes, the
    # audio is stored as it came: compressing must never lose a voice note.
    #
    # This switch is for people's own recordings, and is OFF: speech recognition reads the stored
    # copy, and at 20 kbps it got noticeably worse on noisy Telugu and Hindi (measured, see #268).
    # Recognition comes first. The spoken translations the server makes are compressed either way:
    # nothing transcribes them.
    VOICE_COMPRESS_ENABLED: bool = False
    VOICE_BITRATE_KBPS: int = 20
    FFMPEG_BIN: str = "ffmpeg"
    VOICE_COMPRESS_TIMEOUT_SECONDS: float = 20.0
    # Week 13: setting an elder up from a family member's phone (app/family.py).
    # How many people one moderator or admin may set up in a rolling 24 hours; a retry of a request
    # already made does not count. A soft limit: two requests racing at the edge can pass together.
    FAMILY_SETUPS_PER_DAY: int = 5
    # The most bytes a profile photo upload may have (413 above). Its own setting, not
    # MEDIA_MAX_UPLOAD_BYTES: the elder app shrinks a photo to at most 1024 px before sending it.
    PHOTO_MAX_UPLOAD_BYTES: int = 2 * 1024 * 1024

    # Week 6: durable job queue (app/jobs.py, app/db/models.py's Job). All
    # have sane defaults, unlike MEDIA_STORAGE_ROOT above -- getting one of
    # these wrong doesn't corrupt data or point at nowhere, it just makes
    # the worker loop faster/slower or more/less patient, so there's no
    # fail-loud-at-startup reason to require them.
    JOB_POLL_INTERVAL_SECONDS: float = 1.0
    JOB_LEASE_SECONDS: int = 300
    JOB_MAX_ATTEMPTS: int = 5
    # Test-only escape hatch: tests/conftest.py's app fixture sets this to
    # False so the background worker loop never starts inside a FastAPI
    # TestClient's app -- tests that exercise the queue call
    # app/db/repository.py's functions directly instead. Real deployments
    # always leave this at the default True.
    JOB_WORKER_ENABLED: bool = True

    # Week 6: audio retention sweep (app/retention.py). 30 days is the
    # window mentioned informally so far (infra/backups/README.md's 30-day
    # BACKUP retention is a separate, unrelated setting for a different
    # thing -- this is the first place an actual audio-retention window is
    # enforced as code, not just a sentence in a plan doc). Configurable,
    # not hardcoded, since 30 is a starting guess, not a number anyone
    # signed off on -- see OPEN_QUESTIONS.md.
    MEDIA_RETENTION_DAYS: int = 30
    MEDIA_RETENTION_SWEEP_INTERVAL_SECONDS: float = 3600.0
    # Same test-only escape hatch as JOB_WORKER_ENABLED, same reason:
    # tests/conftest.py sets this False too, so a live sweep loop never
    # runs during a route test.
    MEDIA_RETENTION_SWEEP_ENABLED: bool = True

    # Week 6 Step 2: which AI service to call for anything AI-side (Week 6
    # only ever means services/ai/mock/ -- see app/jobs.py's
    # "transcribe_media" handler and its own module docstring for why real
    # ASR is explicitly Week 8, not now). Defaults to the hostname
    # docker-compose.yml's own `ai-services` service already uses, so this
    # points at the right place automatically once that service is the
    # real thing (or the mock) rather than today's Week-1 health-check
    # skeleton -- see OPEN_QUESTIONS.md for the gap that leaves open right
    # now.
    AI_SERVICE_URL: str = "http://ai-services:8001"

    # Week 7: the real AI services are four separate processes on four ports
    # (speech 8002, moderation 8003, mt 8004, render 8005), while
    # services/ai/mock/ is one server answering all four paths. Each stage
    # therefore has its own optional URL, falling back to AI_SERVICE_URL when
    # unset -- so the mock (and today's single-host default) needs no change.
    AI_TRANSCRIBE_URL: str | None = None
    # Per-language ASR routing, OFF by default (empty = every note goes to AI_TRANSCRIBE_URL, as it
    # always did). M3's plan (#98): Telugu and Hindi to speech_indicconformer, English to speech.
    # JSON in the environment, e.g. {"te": "http://speech-indic:8004", "hi": "http://speech-indic:8004"};
    # the key is the language the SENDER declared (`source_lang`), never a detection. Do not set it
    # until M3 posts his measurements. No automatic fallback if a routed service is down.
    AI_TRANSCRIBE_URLS_BY_LANGUAGE: Annotated[
        dict[str, str], NoDecode, BeforeValidator(_json_map)
    ] = Field(default_factory=dict)
    AI_PIVOT_URL: str | None = None
    AI_MODERATION_URL: str | None = None
    AI_RENDER_URL: str | None = None

    # Per-call timeouts (seconds). Deliberately longer than each service's own
    # limit: moderation gives up at 20s and answers 200 + HOLD (fail closed) --
    # a client that hung up first would turn that decision into a retry. CPU
    # ASR on a cold model is slow (the demo console allows 120s); render does
    # one MT + one TTS pass per target language.
    AI_TRANSCRIBE_TIMEOUT_S: float = 120.0
    # The ASR's decode time grows with the note's length, so 120 s fits one length only: a 33.5 s
    # Telugu note took 67-130 s for the ASR call alone, one of five runs past 120 s (GATE_WEEK8.md).
    # A note gets this many seconds of decode per second of AUDIO (observed worst ~3.9, so 6 leaves
    # about 1.5x), never less than AI_TRANSCRIBE_TIMEOUT_S above and never more than the cap. 0 turns
    # the scaling off. The length is what the client declared, hence the cap. The price of a longer
    # timeout is a longer wait when a call is really stuck, and the job worker is a single loop:
    # a stuck 33 s note holds it ~200 s per attempt instead of 120 s.
    AI_TRANSCRIBE_TIMEOUT_PER_AUDIO_S: float = 6.0
    AI_TRANSCRIBE_TIMEOUT_MAX_S: float = 600.0
    AI_PIVOT_TIMEOUT_S: float = 90.0
    AI_MODERATION_TIMEOUT_S: float = 30.0
    AI_RENDER_TIMEOUT_S: float = 180.0

    # Where the ASR service sees the gateway's media store, as an absolute
    # path (the media_data volume mounted into the ASR container). The real
    # ASR resolves AudioRef.uri as a local path / file:// URI and does not
    # understand the gateway's `media:<id>` scheme, so with this unset it is
    # sent `media:<id>` (fine for the mock, which never opens the file).
    # PROVISIONAL: a shared volume is one of two ways to close that gap; the
    # other is a contract change that is M3's call (OPEN_QUESTIONS.md).
    AI_AUDIO_MOUNT_ROOT: str | None = None

    # The OLD stopgap for the webm_opus gap: label a browser WebM/Opus note as
    # ogg_opus when calling the AI services. contracts/ai 0.2.0 (PR #248) has
    # `webm_opus`, so by default (off) the honest label is sent; turn this on
    # only for an AI service that has not been updated to 0.2.0 yet. ffmpeg
    # sniffs the container from the bytes, so the mislabel decodes, but it IS a
    # mislabel in the request (OPEN_QUESTIONS.md #2).
    AI_ACCEPT_WEBM_AS_OGG_OPUS: bool = False

    # Week 8: how a bearer token becomes a user (app/auth.py, app/tokens.py).
    #   legacy  the default. A token that is a UUID is THAT user (the Week 3 stub: no signature,
    #           no expiry), so nothing existing breaks. A token that looks like a JWT is
    #           still verified strictly.
    #   jwt     ONLY a valid signed token is accepted; a bare UUID is a 401.
    # Turning `jwt` on for a deployment is step 2: the elder app mints its own random UUID in
    # the browser today and has no way to obtain a signed token yet (OPEN_QUESTIONS #32), so
    # switching it on before that would lock every elder out.
    AUTH_MODE: Literal["legacy", "jwt"] = "legacy"
    # How long a signed token lives. There is no refresh and no revocation yet, so this is also
    # how long a stolen one works. Elders are not asked to log in again often; 30 days.
    AUTH_TOKEN_TTL_SECONDS: int = 30 * 24 * 3600

    # Week 7 Phase 5: the pipeline orchestrator (app/pipeline.py,
    # ORCHESTRATOR_DESIGN.md). OFF by default: with it off nothing about
    # message creation or delivery changes, on staging or anywhere. Turning it
    # on needs the AI services reachable (services/ai/mock/ answers all four).
    PIPELINE_ENABLED: bool = False
    # What a classifier NUDGE does to delivery. The chat contract leaves the
    # action -> status mapping open; this assumes a nudge records a notice and
    # still delivers. Set false to hold nudged messages for a human instead.
    PIPELINE_NUDGE_DELIVERS: bool = True
    # One more ASR try with the author's stored language when the speech service answers
    # UNSUPPORTED_LANGUAGE for an UNDECLARED voice note (its auto-detect guessed outside en/hi/te)
    # instead of holding the note. See app/pipeline.py `_asr_language_fallback` for the risk.
    PIPELINE_ASR_LANGUAGE_FALLBACK: bool = True
    # The script guard (app/script_check.py; the Week 8 gate's finding): hold a voice note whose
    # transcript is mostly NOT written in the script of its language (ASR labelled `te`, returned
    # Devanagari) for a person, instead of translating and delivering nonsense. OFF by default: it
    # would send a large share of today's Telugu notes to the moderator queue, so turning it on is a
    # decision. The minimum is the share of the transcript's LETTERS that must be in the script.
    PIPELINE_SCRIPT_CHECK_ENABLED: bool = False
    PIPELINE_SCRIPT_MIN_SHARE: float = 0.5
    # The stuck-pipeline watchdog (app/pipeline_watchdog.py, OPEN_QUESTIONS #20): holds a message
    # whose pipeline is pending but which no queued or running job is working on, so it reaches
    # the moderator queue instead of waiting forever. Runs only with PIPELINE_ENABLED. The grace
    # period is how long a message may have no live job before it is held (a message gets its job
    # in the same transaction, so a healthy one never needs it); it is NOT a deadline for a slow
    # message, which is left alone while its job is queued or running. Same test-only off switch
    # as the other background loops.
    PIPELINE_WATCHDOG_ENABLED: bool = True
    PIPELINE_WATCHDOG_INTERVAL_SECONDS: float = 60.0
    PIPELINE_STUCK_GRACE_SECONDS: float = 120.0
    # Where the GATEWAY sees the render service's output directory (an
    # absolute path). The render service reports a file:// path on ITS disk;
    # the gateway reads the file by name from here, so the two containers may
    # mount the directory at different paths. Unset: rendering audio cannot
    # be ingested and every rendering is text-only (tts_skipped).
    AI_RENDER_AUDIO_ROOT: str | None = None

    # Whether POST /media enqueues a "transcribe_media" job for each new
    # upload (app/jobs.py). Off by default: the job only calls the AI
    # service and LOGS the result -- nothing stores a transcript until Week
    # 7's orchestrator exists -- and on a deployment whose ai-services is
    # still a health-check stub (staging today) every such job would just
    # fail. Real browser voice notes are also webm_opus, which
    # contracts/ai's AudioFormat has no value for (OPEN_QUESTIONS.md #2),
    # so those jobs are rejected as permanent failures anyway. Turn on to
    # exercise the queue end to end against services/ai/mock/.
    TRANSCRIBE_ON_UPLOAD_ENABLED: bool = False

    # Re-schedule delivery of every still-`pending` message at startup
    # (app/recovery.py), so a gateway restart inside or after a message's
    # undo window doesn't strand it forever -- app/undo.py's registry is
    # in-memory. Same test-only off switch as JOB_WORKER_ENABLED:
    # tests/conftest.py disables it so a TestClient's lifespan doesn't scan
    # the test database.
    STARTUP_RECOVERY_ENABLED: bool = True

    # Satsang broadcast (app/satsang.py). The RTMP server calls the gateway's ingest hooks; they are
    # not a user route, so the caller is authenticated by a shared secret instead of a token. UNSET
    # means the hooks refuse everything (503), so nobody can go live until it is configured.
    SATSANG_HOOK_SECRET: str | None = None
    # The RTMP address a speaker's app publishes to, without the key (the key is appended).
    SATSANG_INGEST_BASE_URL: str = "rtmp://localhost:1935/live"
    # Where the HLS playlists are served; an elder's player is given {this}/{session id}.m3u8.
    SATSANG_HLS_PATH: str = "/hls"
    # How early before its start a satsang may go live. There is deliberately no late limit.
    SATSANG_GO_LIVE_EARLY_MINUTES: int = 60


@lru_cache
def get_settings() -> Settings:
    # Constructing Settings() is what validates required env vars are
    # present. app/main.py calls this at import time (module level), not
    # lazily inside a route handler, so a missing DATABASE_URL or JWT_SECRET
    # crashes the process on startup with a readable pydantic error — not
    # silently, the first time some route happens to need it.
    return Settings()
