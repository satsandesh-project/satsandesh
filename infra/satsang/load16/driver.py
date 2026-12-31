"""The speaker, two people messaging each other, and a clock on the stream. Not throttled.

  MODE=baseline  five voice messages and five spoken questions, one at a time, on a quiet stack
  MODE=run       watches the playlist; CARDS=1 puts up a card every two minutes; BUSY=1 sends a
                 voice message every 30 s and reads the speaker's queue every 5 s

Environment: MODE, T0, DURATION, PEOPLE, QUESTIONS, API (the gateway), HLS (the media server)."""

import json
import os
import threading
import time
import uuid
from pathlib import Path

import player as playing
from client import Api, log

PEOPLE = json.loads(Path(os.environ["PEOPLE"]).read_text(encoding="utf-8"))
SID = PEOPLE["session"]
T0 = float(os.environ["T0"])
DURATION = float(os.environ["DURATION"])
ENDS = T0 + DURATION
API, HLS = os.environ["API"], os.environ["HLS"]
RECORDINGS = Path(os.environ["QUESTIONS"])

# when the first card and each voice message go out; shortened by the local smoke test only
CARD_FIRST_S = float(os.environ.get("CARD_FIRST_S", "60"))
MESSAGE_EVERY_S = float(os.environ.get("MESSAGE_EVERY_S", "30"))

CARDS = [
    "Please keep your mind quiet and listen with love.",
    "Serve your parents, and you have served God.",
    "A short prayer every morning is better than a long one once a year.",
    "Speak gently. A kind word costs nothing and stays for a long time.",
    "Do your work well and leave the result to the Lord.",
    "Forgive quickly, so that your own heart can rest.",
    "Share your food before you sit down to eat.",
    "Remember your teacher with gratitude.",
    "Sit together as one family this evening.",
    "Go home in peace and carry this peace with you.",
]


def wait_until(moment):
    time.sleep(max(0.0, min(moment, ENDS) - time.time()))


def recording(name):
    path = RECORDINGS / f"{name}.webm"
    return path.read_bytes(), int(path.with_suffix(".ms").read_text().strip())


def upload(api, name, take):
    """A media reference for a recording. `take` makes each upload's bytes distinct, so that every
    message is its own recording, as a person's would be (a repeat would be answered from the
    row the first one made)."""
    data, ms = recording(name)
    status, _, body = api.request(
        "POST",
        f"/media?format=webm_opus&duration_ms={ms}",
        body=data + b"\0" * take,
        headers={"Content-Type": "audio/webm"},
    )
    if status != 200:
        log("fail", what="upload", status=status)
        return status, None
    stored = json.loads(body)
    return status, {key: stored[key] for key in ("uri", "format", "duration_ms")}


def send_message(api, take):
    status, reference = upload(api, "message-te", take)
    if reference is None:
        return
    status, _, body = api.request(
        "POST",
        "/messages",
        body={
            "client_msg_id": str(uuid.uuid4()),
            "target_type": "user",
            "target_id": PEOPLE["msg_b"]["id"],
            "kind": "voice",
            "media_ref": reference,
            "source_lang": "te",
        },
    )
    if status == 200:
        log("msg", id=json.loads(body)["id"], status=status)
    else:
        log("fail", what="message", status=status)


def ask(index):
    """One spoken question from a listener, for the quiet measurement."""
    person = PEOPLE["listeners"][index]
    api = Api(API, person["token"])
    spoken = "te" if index % 2 == 0 else "hi"
    status, reference = upload(api, f"{spoken}-{index % 3 + 1}", 0)
    if reference is None:
        return
    at = round(time.time(), 3)
    status, _, _ = api.request(
        "POST", f"/sessions/{SID}/questions", body={"media_ref": reference, "source_lang": spoken}
    )
    log("ask", t=at, status=status, asker=person["id"])


def baseline():
    api = Api(API, PEOPLE["msg_a"]["token"])
    for take in range(5):
        wait_until(T0 + take * 120)
        send_message(api, take + 1)
        wait_until(T0 + take * 120 + 60)
        ask(take)
    wait_until(ENDS)


def observe():
    """When each segment first appeared: what 'behind live' is measured against."""
    api = Api(HLS)
    seen = set()
    while time.time() < ENDS:
        status, _, body = api.request("GET", f"/hls/{SID}.m3u8")
        if status == 200:
            first, _, segments = playing.parse_playlist(body.decode())
            for offset, (duration, _uri) in enumerate(segments):
                if first + offset not in seen:
                    seen.add(first + offset)
                    log("seg", seq=first + offset, dur=duration)
        time.sleep(0.5)


def speak():
    api = Api(API, PEOPLE["speaker"]["token"])
    for number, text in enumerate(CARDS):
        due = T0 + CARD_FIRST_S + number * 120
        if due >= ENDS - min(60, CARD_FIRST_S):
            return
        wait_until(due)
        status, _, body = api.request(
            "POST", f"/sessions/{SID}/captions", body={"text": text, "source_language": "en"}
        )
        if status != 201:
            log("fail", what="card", status=status)
            continue
        card = json.loads(body)["id"]
        clicked = round(time.time(), 3)
        status, _, _ = api.request("POST", f"/sessions/{SID}/captions/{card}/show")
        if status == 200:
            log("card", id=card, t_show=clicked)
        else:
            log("fail", what="show", status=status)


def messages():
    api = Api(API, PEOPLE["msg_a"]["token"])
    number = 0
    while T0 + MESSAGE_EVERY_S * (number + 1) < ENDS - MESSAGE_EVERY_S:
        wait_until(T0 + MESSAGE_EVERY_S * (number + 1))
        send_message(api, 100 + number)
        number += 1


def queue():
    api = Api(API, PEOPLE["speaker"]["token"])
    while time.time() < ENDS:
        status, _, body = api.request("GET", f"/sessions/{SID}/questions")
        if status == 200:
            log("queue", ids=[item["id"] for item in json.loads(body)["items"]])
        else:
            log("fail", what="queue", status=status)
        time.sleep(5)


def main():
    if os.environ["MODE"] == "baseline":
        return baseline()
    jobs = [observe]
    if os.environ.get("CARDS") == "1":
        jobs.append(speak)
    if os.environ.get("BUSY") == "1":
        jobs += [messages, queue]
    threads = [threading.Thread(target=job) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
