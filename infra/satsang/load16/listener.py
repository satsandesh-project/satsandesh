"""One light listener, doing what the listen page does: plays the stream (player.py), polls the
card as satsang_cards.js does, re-reads the list every 12 s, and, in the runs with questions,
asks one spoken question and then looks at it every 8 s as satsang_ask.js does.

Settings come from the environment: INDEX, BASE, CAFILE, T0 (epoch seconds), DURATION, ASK (1 to
ask), PEOPLE (the file seed.py wrote), QUESTIONS (a folder of te-*.webm and hi-*.webm with a
<name>.ms file beside each)."""

import json
import os
import random
import threading
import time
from pathlib import Path

import player as playing
from client import Api, log

ASK_FROM_S = float(
    os.environ.get("ASK_FROM_S", "120")
)  # questions start at minute 2 and are spread over two minutes (TARGETS.md)
ASK_OVER_S = float(os.environ.get("ASK_OVER_S", "120"))
START_SPREAD_S = float(os.environ.get("START_SPREAD_S", "30"))

INDEX = int(os.environ["INDEX"])
BASE = os.environ["BASE"]
CAFILE = os.environ.get("CAFILE") or None
T0 = float(os.environ["T0"])
DURATION = float(os.environ["DURATION"])
PEOPLE = json.loads(Path(os.environ["PEOPLE"]).read_text(encoding="utf-8"))
ME = PEOPLE["listeners"][INDEX]
SID = PEOPLE["session"]
ENDS = T0 + DURATION

lock = threading.Lock()
player = playing.Player()


def over():
    return time.time() >= ENDS


def wait(seconds):
    time.sleep(max(0.0, min(seconds, ENDS - time.time())))


def media():
    api = Api(BASE, cafile=CAFILE)
    wait(T0 + random.random() * START_SPREAD_S - time.time())
    log("play")
    last_newest = None
    while not over():
        loaded = time.time()
        status, _, body = api.request("GET", f"/hls/{SID}.m3u8")
        if status != 200:
            if status != 404:  # 404: not on the air yet
                log("fail", what="playlist", status=status)
            wait(1.0)
            continue
        first, target, segments = playing.parse_playlist(body.decode())
        with lock:
            player.update_playlist(first, target, segments)
        newest = first + len(segments)
        while not over():
            with lock:
                wanted = player.next_fetch()
            if wanted is None:
                break
            seq, uri = wanted
            status, _, _ = api.request("GET", f"/hls/{uri}")
            if status != 200:
                log("fail", what="segment", status=status)
                break
            with lock:
                player.fetched(seq, time.time())
        # hls.js reloads a live playlist every target duration, sooner when it had not moved
        reload_after = target if newest != last_newest else target / 2
        last_newest = newest
        wait(loaded + reload_after - time.time())


def clock():
    sampled = 0.0
    while not over():
        now = time.time()
        with lock:
            player.tick(now)
            position = player.position()
        if position is not None and now - sampled >= 5.0:
            sampled = now
            log("sample", seq=position[0], off=position[1])
        time.sleep(0.1)


def page():
    """The screen's one-second clock: the card and the list."""
    api = Api(BASE, ME["token"], CAFILE)
    etag, card, received, next_card, next_list, asked_after = None, None, 0.0, 0.0, 0.0, None
    shown = set()
    wait(T0 + random.random() * 4 - time.time())
    while not over():
        tick = time.time()
        ran_out = card and asked_after != received and tick >= received + card["expires_in_s"]
        if tick >= next_card or ran_out:
            if card:
                asked_after = received
            headers = {"If-None-Match": etag} if etag else {}
            status, answer, body = api.request(
                "GET", f"/sessions/{SID}/captions/current?lang={ME['lang']}", headers=headers
            )
            next_card = time.time() + 4 + random.uniform(-1, 1)
            if status == 200:
                etag = answer.get("ETag")
                card, received = json.loads(body).get("card"), time.time()
            elif status != 304:
                log("fail", what="card", status=status)
                next_card = time.time() + 8 + random.uniform(-1, 1)
        now = time.time()
        if card and received + card["visible_in_s"] <= now < received + card["expires_in_s"]:
            key = (card["id"], bool(card["in_your_language"]))
            if key not in shown:
                shown.add(key)
                log("card", id=key[0], own=key[1])
        if tick >= next_list:
            next_list = tick + 12
            status, _, _ = api.request("GET", "/sessions")
            if status != 200:
                log("fail", what="list", status=status)
        time.sleep(max(0.0, tick + 1.0 - time.time()))


def ask():
    api = Api(BASE, ME["token"], CAFILE)
    wait(T0 + ASK_FROM_S + ASK_OVER_S * INDEX / len(PEOPLE["listeners"]) - time.time())
    if over():
        return
    # the recording's language, which for an English reader is one of the two
    spoken = ME["lang"] if ME["lang"] in ("te", "hi") else ("te" if INDEX % 2 else "hi")
    recordings = sorted(Path(os.environ["QUESTIONS"]).glob(f"{spoken}-*.webm"))
    recording = recordings[INDEX % len(recordings)]
    ms = int(recording.with_suffix(".ms").read_text().strip())
    status, _, body = api.request(
        "POST",
        f"/media?format=webm_opus&duration_ms={ms}",
        body=recording.read_bytes(),
        headers={"Content-Type": "audio/webm"},
    )
    if status == 200:
        stored = json.loads(body)
        reference = {key: stored[key] for key in ("uri", "format", "duration_ms")}
        status, _, _ = api.request(
            "POST",
            f"/sessions/{SID}/questions",
            body={"media_ref": reference, "source_lang": spoken},
        )
    log("ask", status=status, asker=ME["id"])
    if status != 201:
        return
    while not over():
        wait(8.0)
        status, _, _ = api.request("GET", f"/sessions/{SID}/questions/mine")
        if status != 200 and not over():
            log("fail", what="mine", status=status)


def main():
    log("hello", index=INDEX, lang=ME["lang"])
    threads = [threading.Thread(target=f, daemon=True) for f in (media, clock, page)]
    if os.environ.get("ASK") == "1":
        threads.append(threading.Thread(target=ask, daemon=True))
    for thread in threads:
        thread.start()
    wait(T0 + DURATION - time.time())
    for thread in threads:
        thread.join(timeout=45)
    with lock:
        player.finish(min(time.time(), ENDS))
        log("end", started_at=player.started_at, stalls=player.stalls, skips=player.skips)


if __name__ == "__main__":
    main()
