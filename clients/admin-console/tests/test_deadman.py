"""The dead-man's switch: the monitor says "still here" to a second machine, and that
machine speaks up when it stops."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import httpx
import pytest
from alerting import channels, deadman
from alerting.__main__ import build, settings_from_env
from alerting.channels import Sender
from alerting.heartbeat import Heartbeat
from alerting.monitor import Monitor
from alerting.store import Store

TOKEN = "beat-test-token-123456"
MINUTE = 60


class Fake:
    name, title = "email", "Email alerts"

    def __init__(self):
        self.got = []

    def send(self, notice):
        self.got.append(notice)


class Second:
    """The receiver on the other machine, with a fake clock."""

    def __init__(self, folder, now: float = 1_000_000.0):
        self.folder, self.now, self.fake = folder, now, Fake()
        self.start()

    def start(self):
        store = Store(self.folder / "deadman.db")
        self.watch = deadman.Watch(store, silence=180, repeat=3600, now=self.now)
        self.sender = Sender(store, [self.fake])

    def run(self, minutes: float, beating: bool = False):
        for _ in range(round(minutes * 4)):
            self.now += 15
            if beating:
                self.watch.beat(self.now)
            self.watch.check(self.now)
            self.sender.send(self.now)

    def kinds(self):
        return [n["kind"] for n in self.fake.got]


def clean_env(**extra: str) -> dict:
    """This machine's environment without any setting of ours."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("MONITOR_", "DEADMAN_"))}
    return kept | {"PYTHONPATH": str(deadman.ROOT)} | extra


# -- the receiver --


def test_while_it_hears_the_monitor_it_says_nothing(tmp_path):
    second = Second(tmp_path)
    second.run(30, beating=True)
    assert second.kinds() == []


def test_silence_is_told_once_and_repeated_hourly(tmp_path):
    second = Second(tmp_path)
    second.run(5, beating=True)
    second.run(2.5)
    assert second.kinds() == []
    second.run(2)
    assert second.kinds() == ["opened"]
    first = second.fake.got[0]
    assert first["severity"] == "critical" and "heard from the monitor" in first["message"]
    second.run(57)
    assert second.kinds() == ["opened"]
    second.run(3)
    assert second.kinds() == ["opened", "reminder"]


def test_the_return_is_told(tmp_path):
    second = Second(tmp_path)
    second.run(5, beating=True)
    second.run(10)
    second.run(1, beating=True)
    assert second.kinds() == ["opened", "resolved"]
    second.run(1, beating=True)
    assert len(second.fake.got) == 2


def test_never_having_heard_anything_is_also_said(tmp_path):
    second = Second(tmp_path)
    second.run(5)
    assert second.kinds() == ["opened"]
    assert "since this receiver started" in second.fake.got[0]["message"]


def test_a_restarted_receiver_listens_before_it_speaks_and_does_not_repeat(tmp_path):
    second = Second(tmp_path)
    second.run(5, beating=True)
    second.now += 2 * 3600  # the second machine was off
    second.start()
    second.run(2)
    assert second.kinds() == []  # the monitor gets its chance to speak
    second.run(3)
    assert second.kinds() == ["opened"]
    second.start()
    second.run(5)
    assert second.kinds() == ["opened"]


def test_its_messages_do_not_offer_a_command_that_would_not_work():
    notice = {**deadman.notice("opened", 0, 100, "Gone quiet."), "kind": "opened"}
    subject, body = channels.wording(notice)
    assert subject.startswith("[SatSandesh] Act now:")
    assert "What to do:" in body and "python -m alerting ack" not in body


def test_a_switch_that_can_tell_nobody_will_not_start(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", "alerting.deadman"],
        env=clean_env(DEADMAN_TOKEN=TOKEN, DEADMAN_STATE_DIR=str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1 and "nobody" in done.stderr


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"DEADMAN_TOKEN": "short"},
        {"DEADMAN_TOKEN": TOKEN, "DEADMAN_SILENCE_SECONDS": "5"},
        {"DEADMAN_TOKEN": TOKEN, "DEADMAN_REPEAT_MINUTES": "0"},
        {"DEADMAN_TOKEN": TOKEN, "DEADMAN_LISTEN": "nowhere"},
    ],
)
def test_receiver_settings_that_cannot_work_are_refused(env):
    with pytest.raises(ValueError):
        deadman.settings_from_env(env)


def test_the_receiver_takes_a_beat_only_with_the_token(tmp_path):
    watch = deadman.Watch(Store(tmp_path / "d.db"), silence=180, repeat=3600, now=0)
    server = deadman.serve(watch, TOKEN, "127.0.0.1", 0, clock=lambda: 50.0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/beat"
    try:
        with httpx.Client(trust_env=False) as client:
            assert client.post(url, json={}).status_code == 401
            assert watch.last_beat() is None
            headers = {"Authorization": f"Bearer {TOKEN}"}
            assert client.post(url, json={}, headers=headers).status_code == 200
        assert watch.last_beat() == 50.0
    finally:
        server.shutdown()
        server.server_close()


# -- the monitor's side --


def beating(answers: list, token: str = TOKEN) -> Heartbeat:
    def handle(request):
        answers.append(request)
        return httpx.Response(handle.status)

    handle.status = 200
    client = httpx.Client(transport=httpx.MockTransport(handle))
    heart = Heartbeat("https://second.test/beat", token, client)
    heart.handler = handle
    return heart


def test_with_a_token_the_beat_is_a_post_to_our_receiver():
    seen = []
    beating(seen).send(1.0)
    assert seen[0].method == "POST"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(seen[0].content) == {"at": 1.0}


def test_without_a_token_it_is_a_plain_get_as_an_uptime_kuma_push_monitor_wants():
    seen = []
    beating(seen, token="").send(1.0)
    assert seen[0].method == "GET" and "authorization" not in seen[0].headers


def test_a_second_machine_that_does_not_answer_is_an_alert_here(caplog):
    heart = beating([])
    assert heart.conditions(0)[0].status == "unknown"
    heart.send(1)
    assert heart.conditions(2)[0].status == "ok"
    heart.handler.status = 500
    for at in (3, 4):
        heart.send(at)
    assert heart.conditions(5)[0].status == "ok"
    heart.send(6)
    (bad,) = heart.conditions(7)
    assert (bad.rule, bad.status, bad.severity) == ("heartbeat", "firing", "warning")
    assert "second.test" not in caplog.text  # the address can hold a secret


def test_the_monitor_beats_after_each_round_of_checks_and_before_sending(tmp_path):
    order = []

    class Beat:
        def send(self, now):
            order.append("beat")

        def conditions(self, now):
            return []

    class Slow:
        def send(self, now):
            order.append("send")

        def conditions(self, now):
            return []

    Monitor(Store(tmp_path / "m.db"), [], sender=Slow(), heartbeat=Beat()).tick()
    assert order == ["beat", "send"]


def monitor(tmp_path, env):
    with httpx.Client() as client:
        built = build(settings_from_env({"MONITOR_STATE_DIR": str(tmp_path)}), client, env)
    built.probes = []
    return built


def test_without_a_second_machine_the_health_page_says_so(tmp_path):
    snapshot = monitor(tmp_path, {}).tick()
    assert any("Dead-man" in item["name"] for item in snapshot["not_measured"])


def test_a_heartbeat_address_that_cannot_work_is_said(tmp_path):
    built = monitor(tmp_path, {"MONITOR_HEARTBEAT_URL": "second.test"})
    assert built.heartbeat is None
    found = {c["rule"]: c for c in built.tick()["conditions"]}
    assert "MONITOR_HEARTBEAT_URL" in found["channel_settings"]["message"]


def test_the_second_machine_needs_only_httpx():
    code = (
        "import sys, alerting.deadman; "
        "bad = {'pywebpush', 'py_vapid', 'cryptography', 'reflex'} & set(sys.modules); "
        "sys.exit(1 if bad else 0)"
    )
    done = subprocess.run([sys.executable, "-c", code], env=clean_env(), timeout=60)
    assert done.returncode == 0
