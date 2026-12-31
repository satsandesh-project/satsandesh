"""unattended.sh against a made-up host.sh and docker: the order of the steps, and every way it
stops. Run from this folder: python -m pytest -q"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import report

HERE = Path(__file__).parent
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")  # not WSL's bash, which is first on PATH
BASH = str(GIT_BASH) if GIT_BASH.exists() else shutil.which("bash")

GOOD = {
    "sound": {"listeners": 3, "never_started": 0, "max_behind_s": 14.0},
    "captions": [{"listeners": 3, "own_never": 0}],
    "questions": {"asked": 3, "accepted": 3, "lost": 0},
    "messages": {"sent": 6, "unfinished": 0},
}

FAKE_HOST = r"""
echo "$*" >> "$CALLS"
case "$1 ${2:-}" in
  "run smoke") mkdir -p "$WORK/results/smoke"
    cp "$SMOKE_REPORT" "$WORK/results/smoke/report.json" ;;
  "run a") if [ -n "${HANG_A:-}" ]; then  # as host.sh: tidies up on the way out
      trap 'echo cleaned >> "$CALLS"' EXIT
      trap 'exit 143' INT TERM
      sleep 30; echo survived >> "$CALLS"
    fi ;;
  "run b") if [ -n "${FAIL_B:-}" ]; then exit 1; fi ;;
esac
exit 0
"""

ALL = ["up", "voices", "run baseline", "run smoke", "run a", "run b", "run c", "run d", "run cl"]


def when(seconds_from_now):
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds_from_now)
    return moment.strftime("%Y-%m-%d %H:%M:%S +0000")


@pytest.fixture
def night(tmp_path):
    (tmp_path / "host.sh").write_bytes(FAKE_HOST.encode())
    (tmp_path / "docker.sh").write_bytes(b'echo "${EXISTING:-}"\n')
    (tmp_path / "meminfo").write_text("MemAvailable:   26214400 kB\n", encoding="utf-8")
    (tmp_path / "work").mkdir()
    (tmp_path / "smoke.json").write_text(json.dumps(GOOD), encoding="utf-8")

    def run(**extra):
        env = dict(
            os.environ,
            HOST=(tmp_path / "host.sh").as_posix(),
            DOCKER=f"bash {(tmp_path / 'docker.sh').as_posix()}",
            MEMINFO=(tmp_path / "meminfo").as_posix(),
            WORK=(tmp_path / "work").as_posix(),
            PYTHON=Path(sys.executable).as_posix(),
            CALLS=(tmp_path / "calls").as_posix(),
            SMOKE_REPORT=(tmp_path / "smoke.json").as_posix(),
            POLL="1",
            START_AT=when(0),
            UNTIL=when(4 * 3600),
        )
        env.update(extra)
        script = (HERE / "unattended.sh").as_posix()
        done = subprocess.run([BASH, script], env=env, capture_output=True, text=True, timeout=120)
        calls = tmp_path / "calls"
        said = calls.read_text(encoding="utf-8").split("\n") if calls.exists() else []
        return done, [c for c in said if c]

    run.folder = tmp_path
    return run


def later(seconds, action):
    timer = threading.Timer(seconds, action)
    timer.start()
    return timer


def test_every_step_in_order_and_the_stack_is_taken_down(night):
    done, calls = night()
    assert done.returncode == 0, done.stdout + done.stderr
    assert calls == [*ALL, "down"]


def test_a_broken_smoke_run_stops_before_any_long_run(night):
    broken = dict(GOOD, sound={"listeners": 3, "never_started": 3, "max_behind_s": None})
    (night.folder / "smoke.json").write_text(json.dumps(broken), encoding="utf-8")
    done, calls = night()
    assert done.returncode != 0
    assert calls == ["up", "voices", "run baseline", "run smoke", "down"]
    assert "never started" in done.stdout


def test_the_stop_file_kills_the_running_step_and_takes_the_stack_down(night):
    timer = later(8, lambda: (night.folder / "STOP").touch())
    began = time.time()
    done, calls = night(HANG_A="1")
    timer.cancel()
    assert time.time() - began < 30
    assert calls == [*ALL[:5], "cleaned", "down"]
    assert "STOP" in done.stdout


def test_memory_under_4_gb_stops_the_same_way(night):
    low = "MemAvailable:    3000000 kB\n"
    timer = later(8, lambda: (night.folder / "meminfo").write_text(low, encoding="utf-8"))
    done, calls = night(HANG_A="1")
    timer.cancel()
    assert calls == [*ALL[:5], "cleaned", "down"]
    assert "memory" in done.stdout


def test_a_failed_step_ends_the_night(night):
    done, calls = night(FAIL_B="1")
    assert done.returncode != 0
    assert calls == [*ALL[:6], "down"]


def test_a_run_that_cannot_finish_inside_the_slot_is_not_started(night):
    done, calls = night(UNTIL=when(600))
    assert calls == ["up", "voices", "run baseline", "run smoke", "down"]
    assert "not enough time" in done.stdout


def test_someone_elses_w16_stack_is_left_alone(night):
    done, calls = night(EXISTING="abc123")
    assert done.returncode != 0
    assert calls == []


def test_a_stop_while_waiting_for_the_hour_starts_nothing(night):
    timer = later(4, lambda: (night.folder / "STOP").touch())
    done, calls = night(START_AT=when(60))
    timer.cancel()
    assert calls == []


def test_it_refuses_to_guess_the_hour(night):
    for extra in ({"START_AT": ""}, {"UNTIL": ""}, {"START_AT": when(-7200)}):
        done, calls = night(**extra)
        assert done.returncode != 0, extra
        assert calls == []


def test_what_makes_a_smoke_run_broken():
    assert report.smoke_problems(GOOD) == []
    no_translation = dict(GOOD, captions=[{"listeners": 3, "own_never": 2}])
    assert report.smoke_problems(no_translation)
    assert report.smoke_problems(dict(GOOD, questions={"asked": 3, "accepted": 1, "lost": 2}))
    assert report.smoke_problems(dict(GOOD, messages={"sent": 6, "unfinished": 6}))
    assert report.smoke_problems({"sound": GOOD["sound"]})
    # one translation missing is a finding for the report, not a broken test
    assert report.smoke_problems(dict(GOOD, captions=[{"listeners": 3, "own_never": 1}])) == []
